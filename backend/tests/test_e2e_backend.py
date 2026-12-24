from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "test_muse_cp.db"
    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    import app.config as cfg
    import app.db as db_mod
    import app.routers.auth as auth_router_mod
    import app.routers.edge as edge_mod

    auth_router_mod._FAILED_LOGINS.clear()

    monkeypatch.setattr(cfg, "DB_PATH", db_file)
    monkeypatch.setattr(cfg, "UPLOADS_DIR", uploads_dir)
    monkeypatch.setattr(db_mod, "DB_PATH", db_file)
    monkeypatch.setattr(db_mod, "UPLOADS_DIR", uploads_dir)
    monkeypatch.setattr(edge_mod, "UPLOADS_DIR", uploads_dir)
    monkeypatch.setenv("MUSE_ADMIN_PASSWORD", "test-admin-pass-123")
    monkeypatch.setenv("MUSE_PLUGIN_KEY", "test-plugin-key-v123")

    db_mod.init_db(db_file)
    from app.main import app

    with TestClient(app) as c:
        yield c


def _login_headers(client: TestClient) -> dict[str, str]:
    bad = client.post("/api/auth/login", json={"password": "wrong"})
    assert bad.status_code == 401
    ok = client.post("/api/auth/login", json={"password": "test-admin-pass-123", "remember": True})
    assert ok.status_code == 200
    token = ok.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_full_onboarding_token_rotation_and_edge_runner(client: TestClient):
    admin_hdr = _login_headers(client)

    # 1. Onboard node 11
    res = client.post("/api/nodes/onboard", json={"node_id": "11", "role_key": "edit"}, headers=admin_hdr)
    assert res.status_code == 200
    node_token = res.json()["token"]
    node_hdr = {"Authorization": f"Bearer {node_token}"}

    # 2. Download cp_runner.py with Bearer auth
    script_resp = client.get("/edge/cp_runner.py", headers=node_hdr)
    assert script_resp.status_code == 200
    assert "Pure Pull V1.2" in script_resp.text

    # 3. First heartbeat -> first_heartbeat=True
    hb = client.post("/api/edge/heartbeat", json={"pid": 1234, "disk_free_gb": 50.2}, headers=node_hdr)
    assert hb.status_code == 200
    assert hb.json()["first_heartbeat"] is True

    # 4. Rotate token -> old token immediately 401, new token 200
    rot = client.post("/api/nodes/11/rotate-token", headers=admin_hdr)
    assert rot.status_code == 200
    new_token = rot.json()["token"]
    assert client.post("/api/edge/heartbeat", json={"pid": 1234}, headers=node_hdr).status_code == 401
    new_hdr = {"Authorization": f"Bearer {new_token}"}
    assert client.post("/api/edge/heartbeat", json={"pid": 1234}, headers=new_hdr).status_code == 200

    # 5. Disable node -> 403 Forbidden on Pure Pull
    dis = client.post("/api/nodes/11/toggle-disabled", headers=admin_hdr)
    assert dis.status_code == 200
    assert dis.json()["node"]["disabled"] is True
    assert client.post("/api/edge/poll", headers=new_hdr).status_code == 403


def test_pure_pull_review_tile_and_publish_backfill_closed_loop(client: TestClient):
    admin_hdr = _login_headers(client)
    onboard = client.post("/api/nodes/onboard", json={"node_id": "02", "role_key": "edit"}, headers=admin_hdr)
    node_hdr = {"Authorization": f"Bearer {onboard.json()['token']}"}

    # Seed 1 queued task & 1 tiktok account directly
    from app.db import db_session, local_now_str

    with db_session(write=True) as conn:
        now = local_now_str()
        conn.execute(
            """
            INSERT INTO tasks(id, slug, drama, cid, region, stage, stage_label, assigned_node_id, status, status_label, created_at, updated_at)
            VALUES ('#901', 'us-fasttrack-ep01', 'FastTrack', 'CID01', '美区', 'edit', '剪辑', '02', 'queued', '排队中', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            "INSERT INTO tiktok_accounts(handle, region, nickname, whitelisted, today_count, daily_limit, published_dramas_json, updated_at) VALUES ('demo_creator_us', '美国', 'DemoCreator', 1, 0, 2, '[]', ?)",
            (now,),
        )

    # Poll claims task atomically with attempt_id
    polled = client.post("/api/edge/poll", headers=node_hdr)
    assert polled.status_code == 200
    task = polled.json()["task"]
    assert task["id"] == "#901"
    attempt_id = task["attempt_id"]

    # Chunked upload with SHA-256
    payload = b"fake-mp4-binary-content-1234567890"
    sha = hashlib.sha256(payload).hexdigest()
    init_u = client.post(
        "/api/edge/uploads/init",
        json={"task_id": "#901", "attempt_id": attempt_id, "filename": "ep01.mp4", "total_size": len(payload), "expected_sha256": sha},
        headers=node_hdr,
    )
    assert init_u.status_code == 200
    upl_id = init_u.json()["upload_id"]
    ch = client.put(f"/api/edge/uploads/{upl_id}/chunk?offset=0", content=payload, headers=node_hdr)
    assert ch.status_code == 200
    comp = client.post(f"/api/edge/uploads/{upl_id}/complete", json={"expected_sha256": sha}, headers=node_hdr)
    assert comp.status_code == 200
    assert comp.json()["sha256"] == sha

    # Stale attempt rejected with 409
    stale = client.post("/api/edge/tasks/%23901/submit", json={"attempt_id": "att_wrong"}, headers=node_hdr)
    assert stale.status_code == 409

    # Valid submit lights up a 10x10 review tile
    sub = client.post(
        "/api/edge/tasks/%23901/submit",
        json={
            "attempt_id": attempt_id,
            "ep": "EP01",
            "cover_url": "https://drive.google.com/file/d/COVER901FILEID0001/view",
            "caption_text": "She ran away on her wedding night.\n#demodrama #shortdrama\nSearch FastTrack on DemoDrama",
        },
        headers=node_hdr,
    )
    assert sub.status_code == 200
    tile_id = sub.json()["tile_id"]
    assert tile_id

    # Rework then Pass tile -> auto-creates ManualPublishTask
    rw = client.post(f"/api/review-tiles/{tile_id}/rework", headers=admin_hdr)
    assert rw.status_code == 200
    ps = client.post(f"/api/review-tiles/{tile_id}/pass", headers=admin_hdr)
    assert ps.status_code == 200

    # Browser plugin fetches pending task & marks draft uploaded
    plug = client.get("/api/publish/plugin/next")
    assert plug.status_code == 200
    mt_id = plug.json()["tasks"][0]["id"]
    assert client.post(f"/api/publish/plugin/{mt_id}/draft-uploaded").status_code == 200

    # Human backfills TikTok URL with ? query params -> stripped & synced to performance + accounts
    bf = client.post(
        f"/api/publish/manual-tasks/{mt_id}/backfill",
        json={"raw_url": "https://www.tiktok.com/@demo_creator_us/video/7711223344?is_from_webapp=1"},
        headers=admin_hdr,
    )
    assert bf.status_code == 200
    assert bf.json()["stripped"] is True
    assert bf.json()["cleanUrl"] == "https://www.tiktok.com/@demo_creator_us/video/7711223344"

    # Duplicate URL rejected cleanly
    dup = client.post(
        f"/api/publish/manual-tasks/{mt_id}/backfill",
        json={"raw_url": "https://www.tiktok.com/@demo_creator_us/video/7711223344?sender_device=pc"},
        headers=admin_hdr,
    )
    assert dup.json()["duplicate"] is True

    # Edit existing backfilled URL -> updates manual_tasks & performance without double-incrementing account today_count
    edit_bf = client.post(
        f"/api/publish/manual-tasks/{mt_id}/backfill",
        json={"raw_url": "https://www.tiktok.com/@demo_creator_us/video/8899001122?is_from_webapp=1"},
        headers=admin_hdr,
    )
    assert edit_bf.status_code == 200
    assert edit_bf.json()["ok"] is True
    assert edit_bf.json()["updated"] is True
    assert edit_bf.json()["cleanUrl"] == "https://www.tiktok.com/@demo_creator_us/video/8899001122"
    with db_session(write=False) as conn:
        assert conn.execute("SELECT tiktok_url FROM manual_tasks WHERE id=?", (mt_id,)).fetchone()["tiktok_url"] == "https://www.tiktok.com/@demo_creator_us/video/8899001122"
        assert conn.execute("SELECT COUNT(*) AS c FROM performance WHERE clean_url=?", ("https://www.tiktok.com/@demo_creator_us/video/7711223344",)).fetchone()["c"] == 0
        assert conn.execute("SELECT COUNT(*) AS c FROM performance WHERE clean_url=?", ("https://www.tiktok.com/@demo_creator_us/video/8899001122",)).fetchone()["c"] == 1
        assert conn.execute("SELECT today_count FROM tiktok_accounts WHERE handle='demo_creator_us'").fetchone()["today_count"] == 1

    # Clear/revert wrongly backfilled URL -> resets to 未提交, frees performance URL, decrements account counter
    clr_bf = client.delete(f"/api/publish/manual-tasks/{mt_id}/backfill", headers=admin_hdr)
    assert clr_bf.status_code == 200
    assert clr_bf.json()["ok"] is True
    assert clr_bf.json()["clearedUrl"] == "https://www.tiktok.com/@demo_creator_us/video/8899001122"
    with db_session(write=False) as conn:
        mt_after = conn.execute("SELECT tiktok_url, publish_status FROM manual_tasks WHERE id=?", (mt_id,)).fetchone()
        assert mt_after["tiktok_url"] == "" and mt_after["publish_status"] == "未提交"
        assert conn.execute("SELECT COUNT(*) AS c FROM performance WHERE clean_url=?", ("https://www.tiktok.com/@demo_creator_us/video/8899001122",)).fetchone()["c"] == 0
        assert conn.execute("SELECT today_count FROM tiktok_accounts WHERE handle='demo_creator_us'").fetchone()["today_count"] == 0

    # Re-backfill the freed URL succeeds cleanly again!
    re_bf = client.post(
        f"/api/publish/manual-tasks/{mt_id}/backfill",
        json={"raw_url": "https://www.tiktok.com/@demo_creator_us/video/8899001122"},
        headers=admin_hdr,
    )
    assert re_bf.status_code == 200 and re_bf.json()["ok"] is True and re_bf.json()["duplicate"] is False


def test_void_410_and_doc_versioning(client: TestClient):
    admin_hdr = _login_headers(client)
    onboard = client.post("/api/nodes/onboard", json={"node_id": "03", "role_key": "edit"}, headers=admin_hdr)
    node_hdr = {"Authorization": f"Bearer {onboard.json()['token']}"}

    from app.db import db_session, local_now_str

    with db_session(write=True) as conn:
        now = local_now_str()
        conn.execute(
            "INSERT INTO tasks(id, slug, drama, stage, stage_label, assigned_node_id, status, status_label, attempt_id, created_at, updated_at) VALUES ('#902', 's', 'D', 'edit', '剪辑', '03', 'running', '制作中', 'att_1', ?, ?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO docs(slug, kind, title, tag, version, content, updated_by, updated_at) VALUES ('__master__', 'manual', '手册', '主手册', 48, 'old', 'Admin', ?)",
            (now,),
        )

    assert client.post("/api/tasks/%23902/void", headers=admin_hdr).status_code == 200
    late = client.post("/api/edge/tasks/%23902/submit", json={"attempt_id": "att_1"}, headers=node_hdr)
    assert late.status_code == 410

    upd = client.put("/api/docs/__master__", json={"content": "# v49", "note": "新增红线"}, headers=admin_hdr)
    assert upd.status_code == 200
    assert upd.json()["doc"]["version"] == 49


def test_skill_crud_auto_sync_and_sha256_verification(client: TestClient):
    admin_hdr = _login_headers(client)
    onboard = client.post("/api/nodes/onboard", json={"node_id": "02", "role_key": "edit"}, headers=admin_hdr)
    node_hdr = {"Authorization": f"Bearer {onboard.json()['token']}"}

    # Create edit-only skill & review-only skill
    s1 = client.post(
        "/api/docs",
        json={"slug": "clip_sop", "kind": "skill", "title": "剪辑规范", "target_roles": "edit", "content": "# v1 clip"},
        headers=admin_hdr,
    )
    assert s1.status_code == 200
    s2 = client.post(
        "/api/docs",
        json={"slug": "review_sop", "kind": "skill", "title": "审核规范", "target_roles": "review", "content": "# v1 review"},
        headers=admin_hdr,
    )
    assert s2.status_code == 200

    # Edit node only receives clip_sop
    edge_skills = client.get("/api/edge/skills", headers=node_hdr)
    assert edge_skills.status_code == 200
    skills = edge_skills.json()["skills"]
    assert [s["slug"] for s in skills] == ["clip_sop"]
    sha_v1 = skills[0]["sha256"]

    # Before heartbeat -> missing=1
    nodes_before = client.get("/api/nodes", headers=admin_hdr).json()["nodes"]
    assert nodes_before[0]["skillSync"]["missing"] == 1

    # Heartbeat reports disk SHA-256 -> synced=1
    hb = client.post(
        "/api/edge/heartbeat",
        json={"pid": 99, "installed_skills": [{"slug": "clip_sop", "sha256": sha_v1}]},
        headers=node_hdr,
    )
    assert hb.status_code == 200
    nodes_synced = client.get("/api/nodes", headers=admin_hdr).json()["nodes"]
    assert nodes_synced[0]["skillSync"]["synced"] == 1

    # Admin publishes v2 -> node skillSync immediately becomes outdated=1
    assert client.put("/api/docs/clip_sop", json={"content": "# v2 clip updated"}, headers=admin_hdr).status_code == 200
    nodes_outdated = client.get("/api/nodes", headers=admin_hdr).json()["nodes"]
    assert nodes_outdated[0]["skillSync"]["outdated"] == 1


def test_master_handover_identity_sync_and_production_guard(client: TestClient):
    admin_hdr = _login_headers(client)

    # 1. Onboard 01 (master), 02 (edit), 03 (edit)
    n01 = client.post("/api/nodes/onboard", json={"node_id": "01", "role_key": "master"}, headers=admin_hdr)
    assert n01.status_code == 200
    hdr01 = {"Authorization": f"Bearer {n01.json()['token']}"}

    # Duplicate master onboard rejected with 409
    dup_master = client.post("/api/nodes/onboard", json={"node_id": "09", "role_key": "master"}, headers=admin_hdr)
    assert dup_master.status_code == 409

    n02 = client.post("/api/nodes/onboard", json={"node_id": "02", "role_key": "edit"}, headers=admin_hdr)
    n03 = client.post("/api/nodes/onboard", json={"node_id": "03", "role_key": "edit"}, headers=admin_hdr)
    assert n02.status_code == 200 and n03.status_code == 200
    hdr02 = {"Authorization": f"Bearer {n02.json()['token']}"}
    hdr03 = {"Authorization": f"Bearer {n03.json()['token']}"}

    # Bring 01, 02, 03 online via v2.0.1 heartbeat
    for h in (hdr01, hdr02, hdr03):
        assert client.post("/api/edge/heartbeat", json={"pid": 100, "runner_version": "2.0.1"}, headers=h).status_code == 200

    # 2. Seed a queued edit task + an active running task on 03
    from app.db import db_session, local_now_str

    with db_session(write=True) as conn:
        now = local_now_str()
        conn.execute(
            "INSERT INTO tasks(id, slug, drama, stage, stage_label, assigned_node_id, status, status_label, attempt_id, created_at, updated_at) "
            "VALUES ('#701', 's1', 'DramaA', 'edit', '剪辑', '', 'queued', '待领', NULL, ?, ?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO tasks(id, slug, drama, stage, stage_label, assigned_node_id, status, status_label, attempt_id, created_at, updated_at) "
            "VALUES ('#702', 's2', 'DramaB', 'edit', '剪辑', '03', 'running', '制作中', 'att_old', ?, ?)",
            (now, now),
        )

    # Master 01 must NOT claim queued production task #701
    poll01 = client.post("/api/edge/poll", headers=hdr01)
    assert poll01.status_code == 200
    assert poll01.json()["task"] is None

    # 3. Promote 03 -> master with in_flight_action=abort should fail with 409
    abort_res = client.post(
        "/api/nodes/03/promote-master",
        json={"demote_old_master_to": "supply", "in_flight_action": "abort"},
        headers=admin_hdr,
    )
    assert abort_res.status_code == 409

    # 4. Promote 03 -> master with in_flight_action=requeue succeeds atomically
    prom = client.post(
        "/api/nodes/03/promote-master",
        json={"demote_old_master_to": "supply", "in_flight_action": "requeue"},
        headers=admin_hdr,
    )
    assert prom.status_code == 200
    pdata = prom.json()
    assert pdata["new_master"]["id"] == "03"
    assert pdata["new_master"]["column"] == "master"
    assert pdata["old_master"]["id"] == "01"
    assert pdata["old_master"]["roleLabel"] == "供料"
    assert "#702" in pdata["requeued_tasks"]
    org_ver = pdata["org_version"]
    assert org_ver >= 2

    # 5. Old master 01 can no longer fetch master handover snapshot; new master 03 can
    assert client.get("/api/edge/master/handover", headers=hdr01).status_code == 403
    ho03 = client.get("/api/edge/master/handover", headers=hdr03)
    assert ho03.status_code == 200
    assert ho03.json()["current_master_id"] == "03"
    assert ho03.json()["org_version"] == org_ver

    # 6. New master 03 does NOT claim ordinary production tasks
    poll03 = client.post("/api/edge/poll", headers=hdr03)
    assert poll03.status_code == 200
    assert poll03.json()["task"] is None
    assert poll03.json()["current_master_id"] == "03"

    # 7. Member 02 fetches identity -> does NOT mark synced until heartbeat reports disk write; ack -> 'acked'
    id02 = client.get("/api/edge/identity", headers=hdr02)
    assert id02.status_code == 200
    assert id02.json()["current_master_id"] == "03"
    assert id02.json()["role_version"] == org_ver
    assert "03 · 主脑" in id02.json()["identity_md"]

    nodes_before_hb = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_before_hb["02"]["identitySync"]["status"] == "pending"

    assert client.post(
        "/api/edge/heartbeat",
        json={"pid": 100, "runner_version": "2.0.1", "synced_role_version": org_ver},
        headers=hdr02,
    ).status_code == 200
    nodes_mid = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_mid["02"]["identitySync"]["status"] == "synced"
    assert nodes_mid["01"]["identitySync"]["status"] == "pending"

    ack02 = client.post("/api/edge/identity/ack", json={"role_version": org_ver, "runner_version": "2.0.1"}, headers=hdr02)
    assert ack02.status_code == 200
    nodes_after = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_after["02"]["identitySync"]["status"] == "acked"

    # 8. Dynamic master message routing: to_id='master' resolves to '03'
    msg_res = client.post("/api/edge/messages", json={"to_id": "master", "content": "向新主脑报到"}, headers=hdr02)
    assert msg_res.status_code == 200
    assert msg_res.json()["to_id"] == "03"

    # 9. Current master 03 cannot be disabled; demoted 01 can now be disabled
    assert client.post("/api/nodes/03/toggle-disabled", headers=admin_hdr).status_code == 400
    assert client.post("/api/nodes/01/toggle-disabled", headers=admin_hdr).status_code == 200


def test_codex_audit_regressions_all_p0_and_p1(client: TestClient, tmp_path):
    admin_hdr = _login_headers(client)

    # P1-4: Sending to 'master' when no master exists must return 409 (never broadcast to ALL)
    no_master_bc = client.post("/api/messages/broadcast", json={"target_id": "master", "content": "hello"}, headers=admin_hdr)
    assert no_master_bc.status_code == 409

    # Onboard 01(master), 02(review), 03(edit), 04(edit legacy), 05(edit), 08(review)
    n01 = client.post("/api/nodes/onboard", json={"node_id": "01", "role_key": "master"}, headers=admin_hdr).json()
    n02 = client.post("/api/nodes/onboard", json={"node_id": "02", "role_key": "review"}, headers=admin_hdr).json()
    n03 = client.post("/api/nodes/onboard", json={"node_id": "03", "role_key": "edit"}, headers=admin_hdr).json()
    n04 = client.post("/api/nodes/onboard", json={"node_id": "04", "role_key": "edit"}, headers=admin_hdr).json()
    n05 = client.post("/api/nodes/onboard", json={"node_id": "05", "role_key": "edit"}, headers=admin_hdr).json()
    n08 = client.post("/api/nodes/onboard", json={"node_id": "08", "role_key": "review"}, headers=admin_hdr).json()

    hdr02 = {"Authorization": f"Bearer {n02['token']}"}
    hdr03 = {"Authorization": f"Bearer {n03['token']}"}
    hdr04 = {"Authorization": f"Bearer {n04['token']}"}
    hdr05 = {"Authorization": f"Bearer {n05['token']}"}

    for h in (hdr02, hdr03, hdr05):
        assert client.post("/api/edge/heartbeat", json={"pid": 1, "runner_version": "2.0.1"}, headers=h).status_code == 200
    # 04 is an outdated v2.0.0 runner (must be flagged legacy_runner under v2.0.1 requirement)
    assert client.post("/api/edge/heartbeat", json={"pid": 1, "runner_version": "2.0.0"}, headers=hdr04).status_code == 200

    # P0-1: 03 changes edit->supply (v2) -> acks v2 -> promoted to master -> MUST be v3 & status='pending', stale v2 ack=409
    assert client.patch("/api/nodes/03/role", json={"role_key": "supply"}, headers=admin_hdr).status_code == 200
    v_supply = client.get("/api/edge/identity", headers=hdr03).json()["role_version"]
    assert v_supply >= 2
    assert client.post("/api/edge/identity/ack", json={"role_version": v_supply, "runner_version": "2.0.1"}, headers=hdr03).status_code == 200

    prom03 = client.post("/api/nodes/03/promote-master", json={"demote_old_master_to": "edit"}, headers=admin_hdr)
    assert prom03.status_code == 200
    v_master = prom03.json()["org_version"]
    assert v_master > v_supply
    assert prom03.json()["new_master"]["identitySync"]["status"] == "pending"
    # Stale ack for v_supply must be rejected with 409
    assert client.post("/api/edge/identity/ack", json={"role_version": v_supply, "runner_version": "2.0.1"}, headers=hdr03).status_code == 409

    # P0-2a: Offline node with stale poll_ok=1 and 2020 heartbeat MUST be rejected
    from app.db import db_session, init_db, local_now_str

    with db_session(write=True) as conn:
        conn.execute("UPDATE nodes SET poll_ok=1, last_heartbeat_at='2020-01-01 00:00:00', last_message_at=NULL WHERE id='05'")
    nodes_map = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_map["05"]["health"]["pollOk"] is False
    assert client.post("/api/nodes/05/promote-master", json={"demote_old_master_to": "edit"}, headers=admin_hdr).status_code == 400

    # P0-2b: v2.0.0 runner node 04 is compatible as normal worker (needsRunnerUpgrade=False), but blocked from becoming master (canBeMaster=False)!
    assert nodes_map["04"]["identitySync"]["needsRunnerUpgrade"] is False
    assert nodes_map["04"]["identitySync"]["canBeMaster"] is False
    assert client.post("/api/nodes/04/promote-master", json={"demote_old_master_to": "edit"}, headers=admin_hdr).status_code == 400

    # Bring 05 back online as v2.0.1, give it an active edit task + active upload session
    assert client.post("/api/edge/heartbeat", json={"pid": 2, "runner_version": "2.0.1"}, headers=hdr05).status_code == 200
    with db_session(write=True) as conn:
        now = local_now_str()
        conn.execute(
            "INSERT INTO tasks(id, slug, drama, stage, stage_label, assigned_node_id, status, status_label, attempt_id, created_at, updated_at) "
            "VALUES ('#801', 's801', 'DramaX', 'edit', '剪辑', '05', 'running', '制作中', 'att_05', ?, ?)",
            (now, now),
        )
    # 05 initializes an upload for #801 with att_05
    payload = b"video-bytes-from-old-05"
    up_init = client.post(
        "/api/edge/uploads/init",
        json={"task_id": "#801", "attempt_id": "att_05", "filename": "old.mp4", "total_size": len(payload)},
        headers=hdr05,
    )
    assert up_init.status_code == 200
    up_id = up_init.json()["upload_id"]
    assert client.put(f"/api/edge/uploads/{up_id}/chunk?offset=0", content=payload, headers=hdr05).status_code == 200

    # Promote 05 to master -> #801 is requeued
    prom05 = client.post("/api/nodes/05/promote-master", json={"demote_old_master_to": "edit", "in_flight_action": "requeue"}, headers=admin_hdr)
    assert prom05.status_code == 200
    assert "#801" in prom05.json()["requeued_tasks"]

    # P0-3a: Review node 02 polling MUST NOT claim edit task #801!
    poll02 = client.post("/api/edge/poll", headers=hdr02)
    assert poll02.status_code == 200
    assert poll02.json()["task"] is None

    # Edit node 03 (demoted from master) syncs its new identity version, then claims edit task #801
    v_after_05 = prom05.json()["org_version"]
    assert client.post("/api/edge/heartbeat", json={"pid": 3, "runner_version": "2.0.2", "synced_role_version": v_after_05}, headers=hdr03).status_code == 200
    poll03 = client.post("/api/edge/poll", json={"local_role_version": v_after_05}, headers=hdr03)
    assert poll03.status_code == 200
    assert poll03.json()["task"]["id"] == "#801"
    new_att = poll03.json()["task"]["attempt_id"]
    assert new_att != "att_05"

    # P0-4: Old 05 tries to complete stale upload -> MUST return 409 and persist uploads.status='aborted'
    stale_complete = client.post(f"/api/edge/uploads/{up_id}/complete", json={}, headers=hdr05)
    assert stale_complete.status_code == 409
    with db_session(write=False) as conn:
        up_row = conn.execute("SELECT status FROM uploads WHERE upload_id=?", (up_id,)).fetchone()
    assert up_row["status"] == "aborted"

    # P0-3b: 03 submits #801 -> reviewer_id MUST be chosen from active review nodes (02 or 08), NEVER master 05!
    sub = client.post(
        "/api/edge/tasks/%23801/submit",
        json={
            "attempt_id": new_att,
            "ep": "EP1-10",
            "drive_url": "https://drive.google.com/file/d/VIDEO801FILEID0001/view",
            "cover_url": "https://drive.google.com/file/d/COVER801FILEID0001/view",
            "caption_text": "He lied to protect her secret.\n#demodrama #drama\nSearch DramaX on DemoDrama",
        },
        headers=hdr03,
    )
    assert sub.status_code == 200
    with db_session(write=False) as conn:
        tile = conn.execute("SELECT reviewer_id FROM review_tiles WHERE task_id='#801'").fetchone()
    assert tile is not None and tile["reviewer_id"] in ("02", "08") and tile["reviewer_id"] != "05"

    # P0-5: Legacy DB with duplicate masters migrates cleanly without UNIQUE constraint error
    legacy_db = tmp_path / "legacy_dup_masters.db"
    import sqlite3

    raw = sqlite3.connect(str(legacy_db))
    raw.executescript(
        """
        CREATE TABLE nodes (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, role_label TEXT NOT NULL,
            column_name TEXT NOT NULL, accent_color TEXT NOT NULL, token_hash TEXT, token_preview TEXT,
            state TEXT NOT NULL DEFAULT 'idle', progress INTEGER NOT NULL DEFAULT 0,
            current_task_id TEXT, current_task_title TEXT, attempt_id TEXT, elapsed_min INTEGER NOT NULL DEFAULT 0,
            blocker_note TEXT, disabled INTEGER NOT NULL DEFAULT 0, poll_ok INTEGER NOT NULL DEFAULT 0,
            poll_age_sec INTEGER NOT NULL DEFAULT 999, work_ok INTEGER NOT NULL DEFAULT 0, pid INTEGER,
            fresh_ok INTEGER NOT NULL DEFAULT 1, disk_free_gb REAL NOT NULL DEFAULT 42.0,
            vm_uptime_min INTEGER NOT NULL DEFAULT 0, last_heartbeat_at TEXT, last_message_at TEXT,
            created_at TEXT NOT NULL
        );
        INSERT INTO nodes(id, name, role, role_label, column_name, accent_color, created_at) VALUES
            ('01', '01 · 主脑', 'master', '主脑', 'master', '#EF4444', '2026-01-01 00:00:00'),
            ('06', '06 · 主脑', 'master', '主脑', 'master', '#EF4444', '2026-01-01 00:00:00');
        """
    )
    raw.commit()
    raw.close()

    init_db(legacy_db)
    verify_conn = sqlite3.connect(str(legacy_db))
    masters_after = verify_conn.execute("SELECT id FROM nodes WHERE column_name='master'").fetchall()
    verify_conn.close()
    assert [r[0] for r in masters_after] == ["01"]


def test_round2_audit_queued_handover_reviewer_runner_pagination_and_snapshot_gate(client: TestClient, tmp_path, monkeypatch):
    import importlib.util
    import json
    from pathlib import Path
    from app.db import db_session, local_now_str

    admin_hdr = _login_headers(client)

    # 1. First onboard worker 02 (edit), let it ack v1 -> THEN onboard first master 01 -> 02 must become pending!
    n02 = client.post("/api/nodes/onboard", json={"node_id": "02", "role_key": "edit"}, headers=admin_hdr).json()
    hdr02 = {"Authorization": f"Bearer {n02['token']}"}
    assert client.post("/api/edge/heartbeat", json={"pid": 1, "runner_version": "2.0.1", "synced_role_version": 1}, headers=hdr02).status_code == 200
    assert client.post("/api/edge/identity/ack", json={"role_version": 1, "runner_version": "2.0.1"}, headers=hdr02).status_code == 200

    n01 = client.post("/api/nodes/onboard", json={"node_id": "01", "role_key": "master"}, headers=admin_hdr).json()
    assert n01["node"]["column"] == "master"
    nodes_after_m1 = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_after_m1["02"]["identitySync"]["status"] == "pending"

    # Onboard 03 (supply), 05 (review), 07 (review)
    n03 = client.post("/api/nodes/onboard", json={"node_id": "03", "role_key": "supply"}, headers=admin_hdr).json()
    n05 = client.post("/api/nodes/onboard", json={"node_id": "05", "role_key": "review"}, headers=admin_hdr).json()
    n07 = client.post("/api/nodes/onboard", json={"node_id": "07", "role_key": "review"}, headers=admin_hdr).json()
    hdr03 = {"Authorization": f"Bearer {n03['token']}"}
    hdr05 = {"Authorization": f"Bearer {n05['token']}"}
    hdr07 = {"Authorization": f"Bearer {n07['token']}"}
    for h in (hdr03, hdr05, hdr07):
        assert client.post("/api/edge/heartbeat", json={"pid": 1, "runner_version": "2.0.1"}, headers=h).status_code == 200

    # 2. Seed a queued edit task assigned specifically to 05 + review tiles (tileA on 05, tileD waiting)
    with db_session(write=True) as conn:
        now = local_now_str()
        conn.execute(
            "INSERT INTO tasks(id, slug, drama, stage, stage_label, assigned_node_id, status, status_label, created_at, updated_at) "
            "VALUES ('#951', 'q1', 'DramaQ', 'edit', '剪辑', '05', 'queued', '待领', ?, ?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO review_tiles(id, slot_index, task_id, producer_id, reviewer_id, color, drama, ep, status, updated_at) VALUES "
            "('rt-a', 0, '#901', '02', '05', '#3B82F6', 'DramaA', 'EP1', 'reviewing', ?),"
            "('rt-d', 1, '#902', '02', NULL, '#3B82F6', 'DramaD', 'EP2', 'waiting', ?)",
            (now, now),
        )

    # Supply node 03 must NOT claim edit tasks!
    assert client.post("/api/edge/poll", headers=hdr03).json()["task"] is None

    # 3. Promote reviewer 05 to master -> queued task #951 unbound AND review tile rt-a reassigned to 07!
    prom05 = client.post("/api/nodes/05/promote-master", json={"demote_old_master_to": "edit"}, headers=admin_hdr)
    assert prom05.status_code == 200
    assert "#951" in prom05.json()["requeued_tasks"]
    assert "rt-a" in prom05.json()["reassigned_tiles"]

    # Edit node 02 syncs its new identity version, then claims #951!
    v_p05 = prom05.json()["org_version"]
    assert client.post("/api/edge/heartbeat", json={"pid": 2, "runner_version": "2.0.2", "synced_role_version": v_p05}, headers=hdr02).status_code == 200
    assert client.post("/api/edge/poll", json={"local_role_version": v_p05}, headers=hdr02).json()["task"]["id"] == "#951"

    # Passing rt-a promotes waiting rt-d to active reviewer 07 (NEVER new master 05!)
    pass_res = client.post(
        "/api/review-tiles/rt-a/pass",
        json={
            "drive_link": "https://drive.google.com/file/d/VIDEORTAFILEID0001/view",
            "cover_link": "https://drive.google.com/file/d/COVERRTAFILEID0001/view",
            "caption_text": "One twist changed everything.\n#demodrama #shortdrama\nSearch DramaA on DemoDrama",
        },
        headers=admin_hdr,
    )
    assert pass_res.status_code == 200
    tiles_after = {t["id"]: t for t in pass_res.json()["tiles"]}
    assert tiles_after["rt-d"]["reviewerId"] == "07"

    # 4. Real cp_runner.py tests: 503 handover snapshot failure gate + 55-message pagination + safe skill archiving
    runner_path = Path(__file__).resolve().parents[1] / "edge" / "cp_runner.py"
    spec = importlib.util.spec_from_file_location("cp_runner_test_mod", runner_path)
    cp_runner = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(cp_runner)

    fail_handover = {"enabled": True}

    def fake_http_json(method: str, url: str, token: str, payload=None, timeout: int = 20):
        path = url.replace("http://test", "")
        if fail_handover["enabled"] and path == "/api/edge/master/handover":
            return 503, {"detail": "Service Unavailable"}
        headers = {"Authorization": f"Bearer {token}"}
        resp = client.request(method, path, json=payload, headers=headers)
        try:
            return resp.status_code, resp.json()
        except Exception:
            return resp.status_code, {"raw": resp.text}

    monkeypatch.setattr(cp_runner, "http_json", fake_http_json)

    # 4a. Master 05 runs --once while /handover returns 503 -> MUST NOT be able to ack!
    cp_dir_05 = tmp_path / "cp_05"
    assert cp_runner.run_once("http://test", n05["token"], cp_dir_05) == 0
    assert (cp_dir_05 / "identity.json").exists()
    assert not (cp_dir_05 / "handover.json").exists()

    # Local runner ack raises error, AND direct backend ack returns 409!
    import pytest as _pytest

    with _pytest.raises(RuntimeError):
        cp_runner.ack_identity("http://test", n05["token"], cp_dir_05)
    master_ver = prom05.json()["org_version"]
    assert client.post("/api/edge/identity/ack", json={"role_version": master_ver, "runner_version": "2.0.1"}, headers=hdr05).status_code == 409

    # Lift 503 -> run_once downloads handover.json -> ack succeeds -> backend shows 'acked'!
    fail_handover["enabled"] = False
    assert cp_runner.run_once("http://test", n05["token"], cp_dir_05) == 0
    assert (cp_dir_05 / "handover.json").exists()
    ack_res = cp_runner.ack_identity("http://test", n05["token"], cp_dir_05)
    assert ack_res["ok"] is True
    nodes_final = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_final["05"]["identitySync"]["status"] == "acked"

    # 4b. Send 55 messages to 02 -> real cp_runner.run_once drains ALL 55 messages without skipping #51..#55!
    for i in range(1, 56):
        assert client.post("/api/messages/broadcast", json={"target_id": "02", "content": f"directive-{i}"}, headers=admin_hdr).status_code == 200
    cp_dir_02 = tmp_path / "cp_02"
    assert cp_runner.run_once("http://test", n02["token"], cp_dir_02) == 0
    saved_inbox = json.loads((cp_dir_02 / "inbox.json").read_text(encoding="utf-8"))
    saved_contents = {m["content"] for m in saved_inbox}
    for i in range(1, 56):
        assert f"directive-{i}" in saved_contents

    # 4c. First-upgrade skill archiving: archives known old-role server skill, preserves user private .md file!
    assert client.post("/api/docs", json={"slug": "master_only_sop", "kind": "skill", "title": "主脑规范", "target_roles": "master", "content": "# m"}, headers=admin_hdr).status_code == 200
    assert client.post("/api/docs", json={"slug": "edit_only_sop", "kind": "skill", "title": "剪辑规范", "target_roles": "edit", "content": "# e"}, headers=admin_hdr).status_code == 200
    cp_dir_upgrade = tmp_path / "cp_upgrade"
    (cp_dir_upgrade / "skills").mkdir(parents=True)
    (cp_dir_upgrade / "skills" / "master_only_sop.md").write_text("# old master", encoding="utf-8")
    (cp_dir_upgrade / "skills" / "my_private_note.md").write_text("# private", encoding="utf-8")
    installed, archived = cp_runner.sync_skills("http://test", n02["token"], cp_dir_upgrade)[:2]
    assert "master_only_sop" in archived
    assert (cp_dir_upgrade / "skills" / "_archived" / "master_only_sop.md").exists()
    assert (cp_dir_upgrade / "skills" / "my_private_note.md").exists()


def test_round3_consensus_all_9_fixes(client: TestClient, tmp_path, monkeypatch):
    import importlib.util
    import json
    from pathlib import Path
    import pytest as _pytest
    from app.db import db_session, local_now_str

    admin_hdr = _login_headers(client)

    # Onboard 01(master), 02(supply), 03(edit), 05(sole review), 06(edit)
    n01 = client.post("/api/nodes/onboard", json={"node_id": "01", "role_key": "master"}, headers=admin_hdr).json()
    n02 = client.post("/api/nodes/onboard", json={"node_id": "02", "role_key": "supply"}, headers=admin_hdr).json()
    n03 = client.post("/api/nodes/onboard", json={"node_id": "03", "role_key": "edit"}, headers=admin_hdr).json()
    n05 = client.post("/api/nodes/onboard", json={"node_id": "05", "role_key": "review"}, headers=admin_hdr).json()
    n06 = client.post("/api/nodes/onboard", json={"node_id": "06", "role_key": "edit"}, headers=admin_hdr).json()

    hdr01 = {"Authorization": f"Bearer {n01['token']}"}
    hdr02 = {"Authorization": f"Bearer {n02['token']}"}
    hdr03 = {"Authorization": f"Bearer {n03['token']}"}
    hdr05 = {"Authorization": f"Bearer {n05['token']}"}
    hdr06 = {"Authorization": f"Bearer {n06['token']}"}

    # Bring all online with 2.0.1 / 2.0.2 (05 on 2.0.1 -> allowed to be master, runnerUpdateAvailable=True!)
    for h in (hdr01, hdr02, hdr03, hdr06):
        assert client.post("/api/edge/heartbeat", json={"pid": 1, "runner_version": "2.0.2", "synced_role_version": 1}, headers=h).status_code == 200
    assert client.post("/api/edge/heartbeat", json={"pid": 1, "runner_version": "2.0.1", "synced_role_version": 1}, headers=hdr05).status_code == 200
    nodes_vcheck = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_vcheck["05"]["identitySync"]["canBeMaster"] is True
    assert nodes_vcheck["05"]["identitySync"]["runnerUpdateAvailable"] is True

    # 1. Create a master-only Skill and seed an active review tile owned by sole reviewer 05
    assert client.post("/api/docs", json={"slug": "master_core_sop", "kind": "skill", "title": "主脑核心规范", "target_roles": "master", "content": "# master sop"}, headers=admin_hdr).status_code == 200
    with db_session(write=True) as conn:
        now = local_now_str()
        conn.execute(
            "INSERT INTO review_tiles(id, slot_index, task_id, producer_id, reviewer_id, color, drama, ep, status, updated_at) "
            "VALUES ('rt-sole', 0, '#990', '03', '05', '#3B82F6', 'DramaSole', 'EP1', 'reviewing', ?)",
            (now,),
        )
        conn.execute(
            "INSERT INTO tasks(id, slug, drama, stage, stage_label, assigned_node_id, status, status_label, attempt_id, created_at, updated_at) "
            "VALUES ('#991', 'e1', 'DramaEdit', 'edit', '剪辑', '03', 'running', '制作中', 'att_991', ?, ?),"
            "('#992', 'e2', 'DramaEdit2', 'edit', '剪辑', '06', 'running', '制作中', 'att_992', ?, ?)",
            (now, now, now, now),
        )

    # 2. Sole reviewer 05 swaps with master 01 (demote 01 -> review) -> rt-sole MUST be immediately assigned to 01!
    prom = client.post("/api/nodes/05/promote-master", json={"demote_old_master_to": "review"}, headers=admin_hdr)
    assert prom.status_code == 200
    assert "rt-sole" in prom.json()["reassigned_tiles"]
    with db_session(write=False) as conn:
        tile_after = conn.execute("SELECT status, reviewer_id FROM review_tiles WHERE id='rt-sole'").fetchone()
    assert tile_after["status"] == "reviewing" and tile_after["reviewer_id"] == "01"

    # 3. Manual reassign on 03 (edit): MUST pick 06 (edit), NEVER 02 (supply)!
    re1 = client.post("/api/nodes/03/reassign", headers=admin_hdr)
    assert re1.status_code == 200
    assert re1.json()["target_id"] == "06"

    # Disable 06 and reassign again -> no eligible edit peer -> MUST fall back to public queue (''), NEVER '02'!
    assert client.post("/api/nodes/06/toggle-disabled", headers=admin_hdr).status_code == 200
    with db_session(write=True) as conn:
        conn.execute("UPDATE tasks SET assigned_node_id='03', status='running' WHERE id='#991'")
    re2 = client.post("/api/nodes/03/reassign", headers=admin_hdr)
    assert re2.status_code == 200
    assert re2.json()["target_id"] == ""
    with db_session(write=False) as conn:
        t991 = conn.execute("SELECT assigned_node_id, status FROM tasks WHERE id='#991'").fetchone()
    assert t991["assigned_node_id"] == "" and t991["status"] == "queued"

    # Re-enable 06 for idempotent role test
    assert client.post("/api/nodes/06/toggle-disabled", headers=admin_hdr).status_code == 200
    # 4. Idempotent role change on 06 (already edit) -> no version bump, #992 untouched!
    ver_before = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}["06"]["identitySync"]["roleVersion"]
    idem = client.patch("/api/nodes/06/role", json={"role_key": "edit"}, headers=admin_hdr)
    assert idem.status_code == 200
    assert idem.json().get("idempotent") is True
    assert idem.json()["node"]["identitySync"]["roleVersion"] == ver_before
    with db_session(write=False) as conn:
        assert conn.execute("SELECT status, attempt_id FROM tasks WHERE id='#992'").fetchone()["attempt_id"] == "att_992"

    # 5. Real cp_runner.py tests:
    #    (a) Identity 503 blocks claiming queued edit task #991
    #    (b) Master Skill 503 blocks ack (409 MASTER_SKILLS_INCOMPLETE), then succeeds & handover snapshot shows 'acked'
    #    (c) 205 messages zero-drop in inbox.json
    runner_path = Path(__file__).resolve().parents[1] / "edge" / "cp_runner.py"
    spec = importlib.util.spec_from_file_location("cp_runner_r3_mod", runner_path)
    cp_runner = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(cp_runner)

    faults = {"identity_503": True, "skills_503": False}

    def fake_http_json(method: str, url: str, token: str, payload=None, timeout: int = 20):
        path = url.replace("http://test", "")
        if faults["identity_503"] and path == "/api/edge/identity":
            return 503, {"detail": "Identity Unavailable"}
        if faults["skills_503"] and path == "/api/edge/skills":
            return 503, {"detail": "Skills Unavailable"}
        headers = {"Authorization": f"Bearer {token}"}
        resp = client.request(method, path, json=payload, headers=headers)
        try:
            return resp.status_code, resp.json()
        except Exception:
            return resp.status_code, {"raw": resp.text}

    monkeypatch.setattr(cp_runner, "http_json", fake_http_json)

    # 5a. Node 03 (out of sync because org_version bumped and /identity returns 503) MUST NOT claim #991,
    #     AND its runnerVersion MUST stay '2.0.2' (NEVER overwritten to 'connector' on transient 503!)
    cp_dir_03 = tmp_path / "cp_03"
    assert cp_runner.run_once("http://test", n03["token"], cp_dir_03) == 0
    with db_session(write=False) as conn:
        assert conn.execute("SELECT status, assigned_node_id FROM tasks WHERE id='#991'").fetchone()["status"] == "queued"
    nodes_after_503 = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_after_503["03"]["identitySync"]["runnerVersion"] == "2.0.2"

    # 5b. Master 05 runs with /skills returning 503 -> ack MUST be rejected (local + backend 409 MASTER_SKILLS_INCOMPLETE)!
    faults["identity_503"] = False
    faults["skills_503"] = True
    cp_dir_05 = tmp_path / "cp_05"
    assert cp_runner.run_once("http://test", n05["token"], cp_dir_05) == 0
    assert (cp_dir_05 / "handover.json").exists()
    with _pytest.raises(RuntimeError):
        cp_runner.ack_identity("http://test", n05["token"], cp_dir_05)
    m_ver = prom.json()["org_version"]
    assert client.post(
        "/api/edge/identity/ack",
        json={"role_version": m_ver, "runner_version": "2.0.2", "handover_synced_version": m_ver},
        headers=hdr05,
    ).status_code == 409

    # Lift skills 503 -> run_once syncs master_core_sop -> ack succeeds -> handover snapshot ALSO shows 05 as 'acked'!
    faults["skills_503"] = False
    assert cp_runner.run_once("http://test", n05["token"], cp_dir_05) == 0
    assert cp_runner.ack_identity("http://test", n05["token"], cp_dir_05)["ok"] is True
    ho_after = client.get("/api/edge/master/handover", headers=hdr05).json()
    roster_map = {m["id"]: m for m in ho_after["team_roster"]}
    assert roster_map["05"]["identity_status"] == "acked"

    # 5c. Send 205 messages to 02 -> real cp_runner preserves ALL 205 messages (no 200-item truncation!)
    for i in range(1, 206):
        assert client.post("/api/messages/broadcast", json={"target_id": "02", "content": f"bulk-{i}"}, headers=admin_hdr).status_code == 200
    cp_dir_02 = tmp_path / "cp_02"
    assert cp_runner.run_once("http://test", n02["token"], cp_dir_02) == 0
    saved_205 = json.loads((cp_dir_02 / "inbox.json").read_text(encoding="utf-8"))
    saved_texts = {m["content"] for m in saved_205}
    for i in range(1, 206):
        assert f"bulk-{i}" in saved_texts


def test_connector_only_node_liveness_sse_and_master_promotion(client: TestClient, monkeypatch):
    from app.events import event_bus

    admin_hdr = _login_headers(client)
    n11 = client.post("/api/nodes/onboard", json={"node_id": "11", "role_key": "master"}, headers=admin_hdr).json()
    n12 = client.post("/api/nodes/onboard", json={"node_id": "12", "role_key": "edit"}, headers=admin_hdr).json()
    hdr12 = {"Authorization": f"Bearer {n12['token']}"}

    events_published: list[tuple[str, dict]] = []
    orig_pub = event_bus.publish
    monkeypatch.setattr(event_bus, "publish", lambda ev, data: (events_published.append((ev, data)), orig_pub(ev, data)))

    # Connector-only node 12 calls /poll with claim_task=False (never calls /heartbeat)
    poll_res = client.post("/api/edge/poll", json={"since_message_id": 0, "claim_task": False}, headers=hdr12)
    assert poll_res.status_code == 200
    assert any(ev == "node_heartbeat" and d.get("node_id") == "12" for ev, d in events_published)

    nodes_map = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_map["12"]["health"]["pollOk"] is True
    assert nodes_map["12"]["identitySync"]["runnerVersion"] == "connector"
    assert nodes_map["12"]["identitySync"]["needsRunnerUpgrade"] is False
    assert nodes_map["12"]["identitySync"]["canBeMaster"] is True
    assert nodes_map["12"]["identitySync"]["status"] == "pending"

    # Connector-only node 12 CAN be promoted to master without false legacy_runner 400!
    prom = client.post("/api/nodes/12/promote-master", json={"demote_old_master_to": "edit"}, headers=admin_hdr)
    assert prom.status_code == 200
    assert prom.json()["new_master"]["id"] == "12"

    # Order A: connector -> legacy heartbeat (no runner_version) switches to '1.0.0' and blocks promotion
    hdr11 = {"Authorization": f"Bearer {n11['token']}"}
    assert client.post("/api/edge/poll", json={"since_message_id": 0, "claim_task": False}, headers=hdr11).status_code == 200
    assert client.post("/api/edge/heartbeat", json={"pid": 9}, headers=hdr11).status_code == 200
    nodes_a = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_a["11"]["identitySync"]["runnerVersion"] == "1.0.0"
    assert nodes_a["11"]["identitySync"]["canBeMaster"] is False
    assert client.post("/api/nodes/11/promote-master", json={"demote_old_master_to": "edit"}, headers=admin_hdr).status_code == 400

    # Order B: legacy 1.0.0 -> migrated to safe connector poll switches cleanly to 'connector' and allows promotion!
    assert client.post("/api/edge/poll", json={"since_message_id": 0, "claim_task": False}, headers=hdr11).status_code == 200
    nodes_b = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_b["11"]["identitySync"]["runnerVersion"] == "connector"
    assert nodes_b["11"]["identitySync"]["canBeMaster"] is True
    assert client.post("/api/nodes/11/promote-master", json={"demote_old_master_to": "edit"}, headers=admin_hdr).status_code == 200


def test_infra_compat_and_plugin_cors(client: TestClient, monkeypatch):
    """Verify server-stats reporter auth and browser plugin CORS endpoint."""
    admin_hdr = _login_headers(client)

    n11 = client.post(
        "/api/nodes/onboard",
        json={"node_id": "11", "role_key": "master"},
        headers=admin_hdr,
    ).json()
    hdr11 = {"Authorization": f"Bearer {n11['token']}"}

    # /api/agent/server-stats accepts node token and optional MUSE_INFRA_TOKEN, rejects unauth
    client.cookies.clear()
    assert client.post("/api/agent/server-stats", json={"node": "render-01", "stats": {"cpu_pct": 12.5}}).status_code == 401
    r_node = client.post(
        "/api/agent/server-stats",
        json={
            "node": "render-01",
            "stats": {
                "cpu_pct": 23.4,
                "ffmpeg_count": 3,
                "mem_used_mb": 10240,
                "mem_total_mb": 65536,
                "disk_used_gb": 120,
                "disk_total_gb": 468,
                "load1": 1.8,
            },
        },
        headers=hdr11,
    )
    assert r_node.status_code == 200
    infra = client.get("/api/infra", headers=admin_hdr).json()
    assert infra["hetzner"]["host"] == "render-01"
    assert infra["hetzner"]["mem_used_gb"] == 10.0
    assert infra["hetzner"]["mem_total_gb"] == 64.0
    assert infra["hetzner"]["ffmpeg_count"] == 3

    monkeypatch.setenv("MUSE_INFRA_TOKEN", "infra-secret-xyz")
    r_env = client.post(
        "/api/agent/server-stats",
        json={"node": "render-01", "stats": {"cpu_pct": 44.0, "ffmpeg_count": 5, "mem_used_mb": 20480, "mem_total_mb": 65536}},
        headers={"X-Agent-Token": "infra-secret-xyz"},
    )
    assert r_env.status_code == 200
    assert client.get("/api/infra", headers=admin_hdr).json()["hetzner"]["ffmpeg_count"] == 5

    # Verify browser plugin endpoint CORS preflight and Bearer auth
    r_opt = client.options(
        "/api/plugin/state",
        headers={
            "Origin": "chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert r_opt.status_code == 204
    assert r_opt.headers.get("access-control-allow-origin") == "*"

    r_plug = client.get(
        "/api/plugin/state?account=acc_alpha",
        headers={
            "Origin": "chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "Authorization": f"Bearer {os.environ['MUSE_PLUGIN_KEY']}",
        },
    )
    assert r_plug.status_code == 200
    assert r_plug.headers.get("access-control-allow-origin") == "*"
    assert r_plug.json()["account"] == "acc_alpha"


def test_real_task_canvas_lifecycle_and_idle_ground_truth(client):
    """Verify real-time Dispatch Canvas lifecycle:
    1. Idle online nodes NEVER falsely report state='working' on bare heartbeat.
    2. Master creates & dispatches real tasks via POST /api/edge/tasks (with strict role/stage checks).
    3. Editor starts, updates progress, submits -> lights up 10x10 review tile & wakes dynamic reviewer.
    4. Reviewer rejects (rework) -> wakes editor, re-submit REUSES exact same tile (no duplicates).
    5. Reviewer passes -> clears tile, marks task done, creates manual_task, resets idle states.
    6. Supply ('deliver') task completes cleanly without entering video review matrix.
    """
    admin_hdr = _login_headers(client)

    def onboard(nid: str, role_key: str):
        r = client.post("/api/nodes/onboard", json={"node_id": nid, "role_key": role_key}, headers=admin_hdr)
        assert r.status_code == 200
        return {"Authorization": f"Bearer {r.json()['token']}"}

    hdr01 = onboard("01", "master")
    hdr04 = onboard("04", "edit")
    hdr05 = onboard("05", "review")
    hdr06 = onboard("06", "supply")

    # 1. All nodes send bare heartbeats with NO tasks -> MUST stay 'idle' (never fake 'working')
    for hdr in (hdr01, hdr04, hdr05, hdr06):
        r_hb = client.post("/api/edge/heartbeat", json={"runner_version": "connector", "work_ok": True}, headers=hdr)
        assert r_hb.status_code == 200
    nodes_map = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    for nid in ("01", "04", "05", "06"):
        assert nodes_map[nid]["health"]["pollOk"] is True
        assert nodes_map[nid]["state"] == "idle", f"Node {nid} falsely became working while idle!"

    # 2. Only Master can create tasks; role/stage mismatches are rejected
    assert client.post("/api/edge/tasks", json={"drama": "Alpha", "stage": "edit"}, headers=hdr04).status_code == 403
    assert client.post(
        "/api/edge/tasks",
        json={"drama": "Alpha", "stage": "edit", "assigned_node_id": "06"},
        headers=hdr01,
    ).status_code == 400
    assert client.post(
        "/api/edge/tasks",
        json={"drama": "Alpha", "stage": "edit", "assigned_node_id": "01"},
        headers=hdr01,
    ).status_code == 400

    # Master dispatches real edit task to 04
    r_create = client.post(
        "/api/edge/tasks",
        json={
            "drama": "Tycoon Secret",
            "ep": "EP01-10",
            "cid": "9001",
            "stage": "edit",
            "assigned_node_id": "04",
            "remark": "英语原声已验",
        },
        headers=hdr01,
    )
    assert r_create.status_code == 200
    task_id = r_create.json()["task"]["id"]

    # Master wakes to 'working' coordinating the active queue; 04 remains 'idle' until it starts
    nodes_map = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_map["01"]["state"] == "working"
    assert nodes_map["04"]["state"] == "idle"

    # 3. 04 starts task (idempotent), reports 65% progress, and is visible on GET /api/edge/tasks
    assert client.post(f"/api/edge/tasks/{task_id}/start", headers=hdr01).status_code == 403
    assert client.post(f"/api/edge/tasks/{task_id}/start", headers=hdr06).status_code == 403
    r_start = client.post(f"/api/edge/tasks/{task_id}/start", headers=hdr04)
    assert r_start.status_code == 200
    attempt_id = r_start.json()["attempt_id"]
    assert attempt_id

    r_start_again = client.post(f"/api/edge/tasks/{task_id}/start", headers=hdr04)
    assert r_start_again.status_code == 200
    assert r_start_again.json()["already_started"] is True
    assert r_start_again.json()["attempt_id"] == attempt_id

    r_prog = client.post(
        f"/api/edge/tasks/{task_id}/progress",
        json={"attempt_id": attempt_id, "progress": 65, "stage_label": "压制字幕"},
        headers=hdr04,
    )
    assert r_prog.status_code == 200
    nodes_map = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_map["04"]["state"] == "working"
    assert nodes_map["04"]["progress"] == 65
    assert "压制字幕" in (nodes_map["04"]["currentTaskTitle"] or "")

    # 4. 04 submits finished clip -> 04 returns to 'idle', review_tile lights up, reviewer 05 wakes to 'working'
    r_sub = client.post(
        f"/api/edge/tasks/{task_id}/submit",
        json={
            "attempt_id": attempt_id,
            "ep": "EP01-10",
            "drive_url": "https://drive.google.com/file/d/DEMO1VIDEOFILEID0001/view",
            "cover_url": "https://drive.google.com/file/d/DEMO1COVERFILEID0001/view",
            "caption_text": "The billionaire hid his identity.\n#demodrama #shortdrama\nSearch Tycoon Secret on DemoDrama",
        },
        headers=hdr04,
    )
    assert r_sub.status_code == 200
    tile_id = r_sub.json()["tile_id"]
    assert tile_id
    assert r_sub.json()["reviewer_id"] == "05"

    nodes_map = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_map["04"]["state"] == "idle"
    assert nodes_map["05"]["state"] == "working"

    # 5. Editor 04 cannot pass/rework tiles; Reviewer 05 sees tile via GET /api/edge/review-tiles and triggers rework
    assert client.post(f"/api/edge/review-tiles/{tile_id}/pass", headers=hdr04).status_code == 403
    tiles_05 = client.get("/api/edge/review-tiles?mine=1", headers=hdr05).json()["tiles"]
    assert len(tiles_05) == 1 and tiles_05[0]["id"] == tile_id

    r_rw = client.post(
        f"/api/edge/review-tiles/{tile_id}/rework",
        json={"reason": "00:18 字幕超框"},
        headers=hdr05,
    )
    assert r_rw.status_code == 200
    assert r_rw.json()["tiles"][0]["status"] == "rework"

    # Rework wakes editor 04 back to 'working'
    nodes_map = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_map["04"]["state"] == "working"
    assert nodes_map["05"]["state"] == "working"

    # 04 fixes and re-submits -> MUST reuse the exact same tile_id (zero duplicates)
    r_resub = client.post(
        f"/api/edge/tasks/{task_id}/submit",
        json={
            "attempt_id": attempt_id,
            "ep": "EP01-10",
            "drive_url": "https://drive.google.com/file/d/DEMO2VIDEOFILEID0002/view",
            "cover_url": "https://drive.google.com/file/d/DEMO2COVERFILEID0002/view",
            "caption_text": "The billionaire hid his identity.\n#demodrama #shortdrama\nSearch Tycoon Secret on DemoDrama",
        },
        headers=hdr04,
    )
    assert r_resub.status_code == 200
    assert r_resub.json()["tile_id"] == tile_id
    assert len(client.get("/api/edge/review-tiles", headers=hdr05).json()["tiles"]) == 1

    # 6. Reviewer 05 passes -> tile cleared, manual_task created, BOTH 05 and Master 01 cleanly return to 'idle'
    r_pass = client.post(
        f"/api/edge/review-tiles/{tile_id}/pass",
        json={"note": "终审通过，画质音轨正常"},
        headers=hdr05,
    )
    assert r_pass.status_code == 200
    assert r_pass.json()["manual_task_id"] is not None
    assert r_pass.json()["tiles"] == []

    nodes_map = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_map["04"]["state"] == "idle"
    assert nodes_map["05"]["state"] == "idle"
    assert nodes_map["01"]["state"] == "idle"

    # 7. Supply ('deliver') task completes cleanly without adding a tile to review_tiles
    r_sup = client.post(
        "/api/edge/tasks",
        json={"drama": "Billionaire Comeback", "stage": "deliver", "assigned_node_id": "06"},
        headers=hdr01,
    )
    assert r_sup.status_code == 200
    sup_id = r_sup.json()["task"]["id"]
    sup_att = client.post(f"/api/edge/tasks/{sup_id}/start", headers=hdr06).json()["attempt_id"]
    r_sup_done = client.post(
        f"/api/edge/tasks/{sup_id}/submit",
        json={"attempt_id": sup_att, "note": "全集原片+英文字幕已入仓"},
        headers=hdr06,
    )
    assert r_sup_done.status_code == 200
    assert r_sup_done.json()["supply_done"] is True
    assert client.get("/api/edge/review-tiles", headers=hdr05).json()["tiles"] == []
    nodes_map = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_map["06"]["state"] == "idle"
    assert nodes_map["01"]["state"] == "idle"


def test_inbox_contract_cursor_lag_broadcast_tracker_and_verification(client: TestClient):
    """Regression test for all 5 post-mortem fixes:
    1. /poll returns both 'inbox' and compatible alias 'messages'; /identity exposes contract.
    2. /poll drops misleading 'latest_message_id', keeps 'next_cursor_id' + explicit 'server_latest_message_id'.
    3. ack_message_id & cursor lag alerts (>5 unread -> lagAlert=True).
    4. reply_to_id + Admin ALL broadcast replied/missing tracker.
    5. /api/nodes/{id}/inbox-test closed-loop verification & progress_percent compatibility.
    """
    admin_hdr = _login_headers(client)

    def onboard(nid: str, role_key: str):
        r = client.post("/api/nodes/onboard", json={"node_id": nid, "role_key": role_key}, headers=admin_hdr)
        assert r.status_code == 200
        return {"Authorization": f"Bearer {r.json()['token']}"}

    hdr01 = onboard("01", "master")
    hdr02 = onboard("02", "edit")
    hdr03 = onboard("03", "edit")

    # 1. /identity includes machine-readable API contract
    id_resp = client.get("/api/edge/identity", headers=hdr02).json()
    assert id_resp["contract"]["poll_messages_field"] == "inbox"
    assert id_resp["contract"]["poll_messages_alias"] == "messages"
    assert id_resp["contract"]["poll_cursor_response_field"] == "next_cursor_id"
    assert id_resp["contract"]["poll_ack_request_field"] == "ack_message_id"

    # New nodes explicitly start unverified
    nodes_map = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_map["02"]["inboxSync"]["inboxVerified"] is False
    assert nodes_map["03"]["inboxSync"]["inboxVerified"] is False

    # 2. Send 6 broadcasts + 1 main broadcast so node 03 lags > 5 messages
    bc_ids = []
    for i in range(6):
        rb = client.post("/api/messages/broadcast", json={"target_id": "ALL", "content": f"全员广播测试 #{i+1}"}, headers=admin_hdr)
        assert rb.status_code == 200
        bc_ids.append(int(rb.json()["message"]["id"].replace("msg-", "")))
    main_bc = bc_ids[-1]

    # Node 02 polls -> receives both 'inbox' and 'messages', NO misleading 'latest_message_id'
    p2 = client.post(
        "/api/edge/poll",
        json={"since_message_id": 0, "ack_message_id": 0, "claim_task": False, "runner_version": "connector"},
        headers=hdr02,
    ).json()
    assert "latest_message_id" not in p2
    assert p2["inbox"] == p2["messages"]
    assert len(p2["messages"]) >= 6
    assert p2["server_latest_message_id"] == main_bc
    assert p2["next_cursor_id"] == main_bc

    # Node 03 lags by >=6 messages -> lagAlert MUST be True; after Node 02 acks main_bc -> lagCount=0, lagAlert=False
    p2_ack = client.post(
        "/api/edge/poll",
        json={"since_message_id": main_bc, "ack_message_id": main_bc, "claim_task": False, "runner_version": "connector"},
        headers=hdr02,
    ).json()
    assert p2_ack["inbox"] == [] and p2_ack["messages"] == []
    nodes_map = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_map["02"]["inboxSync"]["lagCount"] == 0
    assert nodes_map["02"]["inboxSync"]["lagAlert"] is False
    assert nodes_map["03"]["inboxSync"]["lagCount"] >= 6
    assert nodes_map["03"]["inboxSync"]["lagAlert"] is True

    # 4. Broadcast tracker: 01 replies with explicit reply_to_id, 02 cites #main_bc in text, 03 does NOT reply
    r_m1 = client.post(
        "/api/edge/messages",
        json={"to_id": "Admin", "kind": "deliver", "reply_to_id": main_bc, "content": "01号主脑已收到"},
        headers=hdr01,
    )
    assert r_m1.status_code == 200 and r_m1.json()["reply_to_id"] == main_bc
    r_m2 = client.post(
        "/api/edge/messages",
        json={"to_id": "Admin", "kind": "deliver", "content": f"02号已收到 #{main_bc}，无遗漏"},
        headers=hdr02,
    )
    assert r_m2.status_code == 200 and r_m2.json()["reply_to_id"] == main_bc

    boot_msgs = client.get("/api/bootstrap?lite=1", headers=admin_hdr).json()["messages"]
    bc_msg = next(m for m in boot_msgs if m["id"] == f"msg-{main_bc}")
    tracker = bc_msg["broadcastTracker"]
    assert tracker["total"] == 3
    assert {r["id"] for r in tracker["replied"]} == {"01", "02"}
    assert [m["id"] for m in tracker["missing"]] == ["03"]

    # 5. Inbox closed-loop verification test for node 03
    r_test = client.post("/api/nodes/03/inbox-test", headers=admin_hdr)
    assert r_test.status_code == 200
    test_msg_id = r_test.json()["test_message_id"]
    test_code = r_test.json()["test_code"]
    assert r_test.json()["node"]["inboxSync"]["inboxVerified"] is False
    assert r_test.json()["node"]["inboxSync"]["pendingTestMsgId"] == test_msg_id

    # Node 03 replies referencing test_msg_id -> automatically flips inboxVerified to True!
    r_r3 = client.post(
        "/api/edge/messages",
        json={"to_id": "Admin", "kind": "deliver", "reply_to_id": test_msg_id, "content": f"03号收到测试 {test_code}"},
        headers=hdr03,
    )
    assert r_r3.status_code == 200
    assert r_r3.json()["inbox_verified"] is True
    nodes_map = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_map["03"]["inboxSync"]["inboxVerified"] is True
    assert nodes_map["03"]["inboxSync"]["pendingTestMsgId"] is None

    # 6. Bonus: progress_percent alias works seamlessly on /api/edge/tasks/{id}/progress
    tid = client.post(
        "/api/edge/tasks",
        json={"drama": "Alias Test", "stage": "edit", "assigned_node_id": "02"},
        headers=hdr01,
    ).json()["task"]["id"]
    att = client.post(f"/api/edge/tasks/{tid}/start", headers=hdr02).json()["attempt_id"]
    r_pp = client.post(
        f"/api/edge/tasks/{tid}/progress",
        json={"attempt_id": att, "progress_percent": 77},
        headers=hdr02,
    )
    assert r_pp.status_code == 200
    assert r_pp.json()["task"]["progress"] == 77


def test_draft_review_stage_auto_sync_and_no_fake_manual_task(client: TestClient):
    """Verify two-stage review (draft vs final):
    1. Editor sending draft package via /api/edge/messages to reviewer 05 auto-lights a 'draft' tile & wakes 05.
    2. Reviewer 05 replying '结论：REWORK' turns that draft tile red ('rework').
    3. Editor re-submitting revised draft reuses the exact same tile ('reviewing', no duplicate).
    4. Reviewer 05 replying '结论：底稿 PASS' clears the draft tile, keeps task running ('底稿PASS·待渲染'),
       and creates ZERO fake manual_tasks!
    5. Subsequent final /submit + /pass completes the task ('done') and DOES create a real manual_task.
    """
    admin_hdr = _login_headers(client)

    def onboard(nid: str, role_key: str):
        r = client.post("/api/nodes/onboard", json={"node_id": nid, "role_key": role_key}, headers=admin_hdr)
        assert r.status_code == 200
        return {"Authorization": f"Bearer {r.json()['token']}"}

    hdr01 = onboard("01", "master")
    hdr05 = onboard("05", "review")
    hdr12 = onboard("12", "edit")
    for hdr in (hdr01, hdr05, hdr12):
        assert client.post("/api/edge/heartbeat", json={"runner_version": "connector"}, headers=hdr).status_code == 200

    # Master creates edit task for 12 and 12 starts it
    tid = client.post(
        "/api/edge/tasks",
        json={"drama": "Betrayed Love", "ep": "EP001-040", "stage": "edit", "assigned_node_id": "12"},
        headers=hdr01,
    ).json()["task"]["id"]
    att = client.post(f"/api/edge/tasks/{tid}/start", headers=hdr12).json()["attempt_id"]

    # 1. 12 sends MIX1 draft package to 05 via Exchange Area message -> auto-creates 'draft' tile & wakes 05
    r_m1 = client.post(
        "/api/edge/messages",
        json={
            "to_id": "05",
            "kind": "deliver",
            "content": f"05 你好，《Betrayed Love》MIX1 底稿（{tid}）证据包交你初审，审过前不开渲。",
        },
        headers=hdr12,
    )
    assert r_m1.status_code == 200
    assert r_m1.json()["draft_review_sync"]["action"] == "draft_submitted"
    tile_id = r_m1.json()["draft_review_sync"]["tile_id"]

    tiles = client.get("/api/review-tiles", headers=admin_hdr).json()["tiles"]
    assert len(tiles) == 1
    assert tiles[0]["id"] == tile_id
    assert tiles[0]["reviewStage"] == "draft"
    assert tiles[0]["reviewerId"] == "05"
    assert tiles[0]["status"] == "reviewing"

    nodes_map = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_map["05"]["state"] == "working"
    assert "底稿初审" in (nodes_map["05"]["currentTaskTitle"] or "")

    # Sending part 2 of the same draft must NOT duplicate the tile
    r_m2 = client.post(
        "/api/edge/messages",
        json={"to_id": "05", "kind": "deliver", "content": f"底稿全文后半（{tid}），MIX1 证据包索引。"},
        headers=hdr12,
    )
    assert r_m2.status_code == 200
    assert len(client.get("/api/review-tiles", headers=admin_hdr).json()["tiles"]) == 1

    # 2. Reviewer 05 rejects draft with explicit REWORK verdict -> tile flips to 'rework'
    r_rw = client.post(
        "/api/edge/messages",
        json={"to_id": "12", "kind": "deliver", "content": f"【05 初审结论：REWORK】任务 {tid} 需补段13原文。"},
        headers=hdr05,
    )
    assert r_rw.status_code == 200
    assert r_rw.json()["draft_review_sync"]["action"] == "draft_rework"
    assert client.get("/api/review-tiles", headers=admin_hdr).json()["tiles"][0]["status"] == "rework"

    # 2b. Editor acking rework ("确认收返工") must keep tile in 'rework' until actual resubmission
    r_ack_rw = client.post(
        "/api/edge/messages",
        json={"to_id": "05", "kind": "deliver", "content": f"【12确认收返工】MIX1 底稿（{tid}）REWORK 收到，修正中。"},
        headers=hdr12,
    )
    assert r_ack_rw.status_code == 200
    assert r_ack_rw.json()["draft_review_sync"] is None
    assert client.get("/api/review-tiles", headers=admin_hdr).json()["tiles"][0]["status"] == "rework"

    # 3. 12 re-submits revised draft -> reuses SAME tile back to 'reviewing'
    r_m3 = client.post(
        "/api/edge/messages",
        json={"to_id": "05", "kind": "deliver", "content": f"12 号补交 MIX1 底稿证据包（{tid}），请复核初审。"},
        headers=hdr12,
    )
    assert r_m3.status_code == 200
    tiles = client.get("/api/review-tiles", headers=admin_hdr).json()["tiles"]
    assert len(tiles) == 1 and tiles[0]["id"] == tile_id and tiles[0]["status"] == "reviewing"

    # 3b. Partial reviewer note ("补证项复检通过...尚缺底稿...此前不放行渲染") must NOT clear draft tile
    r_partial = client.post(
        "/api/edge/messages",
        json={"to_id": "12", "kind": "deliver", "content": f"补证项复检通过，尚缺底稿全文重发，此前不放行渲染（{tid}）。"},
        headers=hdr05,
    )
    assert r_partial.status_code == 200
    assert len(client.get("/api/review-tiles", headers=admin_hdr).json()["tiles"]) == 1

    # 4. Reviewer 05 approves draft (real phrasing "限项复检·补证通过") -> clears tile, keeps task running, ZERO manual_tasks & ZERO inventory!
    boot_before = client.get("/api/bootstrap?lite=1", headers=admin_hdr).json()
    manual_before = boot_before["counts"]["tasks"]
    inv_before = boot_before["counts"]["inventory"]
    r_pass_msg = client.post(
        "/api/edge/messages",
        json={"to_id": "12", "kind": "deliver", "content": f"【05限项复检·补证通过（附裁定）】《Betrayed Love》MIX1（{tid}）补证包亲验通过。"},
        headers=hdr05,
    )
    assert r_pass_msg.status_code == 200
    assert r_pass_msg.json()["draft_review_sync"]["action"] == "draft_pass"
    assert client.get("/api/review-tiles", headers=admin_hdr).json()["tiles"] == []

    # 4b. Editor post-PASS ack mentioning future "证据包" AND Master summary must NEVER falsely re-open draft tile!
    r_post_ack = client.post(
        "/api/edge/messages",
        json={"to_id": "05", "kind": "deliver", "content": f"【12回复】底稿PASS已收到，进入渲染。实测数值随证据包提交（{tid}）。"},
        headers=hdr12,
    )
    assert r_post_ack.status_code == 200
    assert r_post_ack.json()["draft_review_sync"] is None
    r_master_cc = client.post(
        "/api/edge/messages",
        json={"to_id": "05", "kind": "deliver", "content": f"05，收到：12号《Betrayed Love》MIX1底稿PASS，确认开渲（{tid}），成片仍交你终审。"},
        headers=hdr01,
    )
    assert r_master_cc.status_code == 200
    assert client.get("/api/review-tiles", headers=admin_hdr).json()["tiles"] == []

    boot = client.get("/api/bootstrap?lite=1", headers=admin_hdr).json()
    assert boot["counts"]["tasks"] == manual_before  # ZERO fake manual_tasks!
    assert boot["counts"]["inventory"] == inv_before  # ZERO fake inventory!
    t_after_draft = next(t for t in boot["tasks"] if t["id"] == tid)
    assert t_after_draft["status"] == "running"
    assert t_after_draft["statusLabel"] == "底稿PASS·待渲染"
    nodes_map = {n["id"]: n for n in boot["agents"]}
    assert nodes_map["05"]["state"] == "idle"
    assert nodes_map["12"]["state"] == "working"

    # 5. Now 12 submits FINAL rendered clip and 05 calls /pass -> marks done AND creates real manual_task
    r_fin = client.post(
        f"/api/edge/tasks/{tid}/submit",
        json={
            "attempt_id": att,
            "ep": "EP001-020",
            "drive_url": "https://drive.google.com/file/d/FINAL12VIDEOFILE0001/view",
            "cover_url": "https://drive.google.com/file/d/FINAL12COVERFILE0001/view",
            "caption_text": "She walked out and never looked back.\n#demodrama #shortdrama\nSearch Betrayed Love on DemoDrama",
        },
        headers=hdr12,
    )
    assert r_fin.status_code == 200
    fin_tile_id = r_fin.json()["tile_id"]
    assert client.get("/api/review-tiles", headers=admin_hdr).json()["tiles"][0]["reviewStage"] == "final"

    r_fin_pass = client.post(f"/api/edge/review-tiles/{fin_tile_id}/pass", headers=hdr05)
    assert r_fin_pass.status_code == 200
    assert r_fin_pass.json()["manual_task_id"] is not None
    boot2 = client.get("/api/bootstrap?lite=1", headers=admin_hdr).json()
    assert boot2["counts"]["tasks"] == manual_before + 1
    assert boot2["counts"]["inventory"] == inv_before + 1
    assert next(t for t in boot2["tasks"] if t["id"] == tid)["status"] == "done"

    # 5b. Repeated idempotent identity/ack with same role_version must NOT spam delivery_feed
    ver12 = client.get("/api/edge/identity", headers=hdr12).json()["role_version"]
    assert client.post("/api/edge/identity/ack", json={"role_version": ver12, "runner_version": "connector"}, headers=hdr12).status_code == 200
    feed_after_first = len(client.get("/api/bootstrap?lite=1", headers=admin_hdr).json()["feed"])
    assert client.post("/api/edge/identity/ack", json={"role_version": ver12, "runner_version": "connector"}, headers=hdr12).status_code == 200
    assert client.post("/api/edge/identity/ack", json={"role_version": ver12, "runner_version": "connector"}, headers=hdr12).status_code == 200
    feed_after_repeats = len(client.get("/api/bootstrap?lite=1", headers=admin_hdr).json()["feed"])
    assert feed_after_repeats == feed_after_first

    # 6. Multi-batch drama continuity: even after MIX1 passed (task status='done'), submitting MIX2 draft lights a new 'draft' tile!
    r_mix2 = client.post(
        "/api/edge/messages",
        json={
            "to_id": "05",
            "kind": "deliver",
            "content": f"【12】05，请初审《Betrayed Love》MIX2 EP11-20 底稿（task {tid}）。底稿全文+证据包如下。",
        },
        headers=hdr12,
    )
    assert r_mix2.status_code == 200
    assert r_mix2.json()["draft_review_sync"]["action"] == "draft_submitted"
    mix2_tiles = client.get("/api/review-tiles", headers=admin_hdr).json()["tiles"]
    assert len(mix2_tiles) == 1
    assert mix2_tiles[0]["reviewStage"] == "draft"
    assert mix2_tiles[0]["ep"] == "MIX2底稿"


def test_v121_settlement_liveness_start_idempotency_tile_ops_and_plugin_match(client: TestClient):
    """Regression coverage for all 6 v1.2.1 production audit items."""
    from datetime import datetime, timedelta, timezone
    from app.db import db_session
    from app.routers.publish import get_plugin_key

    admin_hdr = _login_headers(client)

    def onboard(nid: str, role_key: str):
        r = client.post("/api/nodes/onboard", json={"node_id": nid, "role_key": role_key}, headers=admin_hdr)
        assert r.status_code == 200
        return {"Authorization": f"Bearer {r.json()['token']}"}

    hdr01 = onboard("01", "master")
    hdr05 = onboard("05", "review")
    hdr07 = onboard("07", "review")
    hdr12 = onboard("12", "edit")
    for hdr in (hdr01, hdr05, hdr07, hdr12):
        assert client.post("/api/edge/heartbeat", json={"runner_version": "connector"}, headers=hdr).status_code == 200
        assert client.post("/api/edge/poll", json={"claim_task": False, "runner_version": "connector"}, headers=hdr).status_code == 200

    # Prepare 3 US accounts + 1 Thai account; fill Beijing today to 42 rows; on tomorrow fill acc_full (2 rows) & acc_same_drama (1 row with same drama)
    bj_today = datetime.now(timezone(timedelta(hours=8))).date()
    today_str = bj_today.isoformat()
    tomorrow_str = (bj_today + timedelta(days=1)).isoformat()
    day3_str = (bj_today + timedelta(days=2)).isoformat()

    for handle, region in [
        ("acc_full", "美国"),
        ("acc_same_drama", "美国"),
        ("acc_clean_target", "美国"),
        ("thai_only_acc", "泰区"),
    ]:
        assert client.post("/api/publish/accounts", json={"handle": handle, "region": region, "daily_limit": 2}, headers=admin_hdr).status_code == 200

    canonical_apostrophe_drama = "Tempted by My Brother's Mafia Rival"
    with db_session(write=True) as conn:
        # Seed canonical drama in inventory with exact apostrophe
        conn.execute(
            """
            INSERT INTO inventory(cid, drama, title, type, episode_range, status, drive_file_id, drive_url, cover_url, caption, caption_text, created_at)
            VALUES ('SEED-1', ?, ?, '成片', 'EP1-10', '已过检', 'SEEDFILEID0000000001', 'https://drive.google.com/file/d/SEEDFILEID0000000001/view', '', '有', 'seed cap', '2026-12-12 10:00:00')
            """,
            (canonical_apostrophe_drama, f"{canonical_apostrophe_drama} EP1-10"),
        )
        # Fill today to 42 manual tasks (all with tiktok_url -> 42/42)
        for i in range(42):
            conn.execute(
                """
                INSERT INTO manual_tasks(date, account, region, drama_title, drive_file_id, drive_link, publish_status, tiktok_url, created_at, updated_at)
                VALUES (?, ?, '美国', ?, ?, ?, '已提交', ?, '2026-12-13 08:00:00', '2026-12-13 08:00:00')
                """,
                (today_str, f"hist_acc_{i % 21}", f"Other Drama {i} EP1-10", f"HISTFID{i:014d}", f"https://drive.google.com/file/d/HISTFID{i:014d}/view", f"https://www.tiktok.com/@x/video/{i}"),
            )
        # On tomorrow: acc_full already has 2 tasks, acc_same_drama already has canonical_apostrophe_drama
        for j in range(2):
            conn.execute(
                """
                INSERT INTO manual_tasks(date, account, region, drama_title, drive_file_id, drive_link, publish_status, tiktok_url, created_at, updated_at)
                VALUES (?, 'acc_full', '美国', ?, ?, ?, '未提交', '', '2026-12-13 09:00:00', '2026-12-13 09:00:00')
                """,
                (tomorrow_str, f"Unrelated Show {j} EP1-10", f"FULLFID{j:014d}", f"https://drive.google.com/file/d/FULLFID{j:014d}/view"),
            )
        conn.execute(
            """
            INSERT INTO manual_tasks(date, account, region, drama_title, drive_file_id, drive_link, publish_status, tiktok_url, created_at, updated_at)
            VALUES (?, 'acc_same_drama', '美国', ?, 'SAMEDRAMAFID00000001', 'https://drive.google.com/file/d/SAMEDRAMAFID00000001/view', '未提交', '', '2026-12-13 09:00:00', '2026-12-13 09:00:00')
            """,
            (tomorrow_str, f"{canonical_apostrophe_drama} EP1-10"),
        )

    # 4. Task-start idempotency & single-read endpoint
    tid = client.post(
        "/api/edge/tasks",
        json={"drama": "Tempted by My Brother’s Mafia Rival EP001-037 MIX2 EP011-020", "stage": "edit", "assigned_node_id": "12"},
        headers=hdr01,
    ).json()["task"]["id"]
    s1 = client.post(f"/api/edge/tasks/{tid}/start", headers=hdr12)
    assert s1.status_code == 200 and s1.json()["already_started"] is False
    att = s1.json()["attempt_id"]
    s2 = client.post(f"/api/edge/tasks/{tid}/start", headers=hdr12)
    assert s2.status_code == 200 and s2.json()["already_started"] is True and s2.json()["attempt_id"] == att
    g_task = client.get(f"/api/edge/tasks/{tid}", headers=hdr12)
    assert g_task.status_code == 200 and g_task.json()["task"]["attemptId"] == att

    # 1 & 6. Submit with cover_url + 3-line caption_text -> tile single-read works -> start stays idempotent even in pending_review!
    cap3 = "She thought he was just her brother's rival.\nSearch Tempted by My Brother's Mafia Rival on DemoDrama.\n#demodrama #shortdrama #us"
    cov_url = "https://drive.google.com/file/d/COVERFILEID1234567890/view"
    vid_url = "https://drive.google.com/file/d/VIDEOFILEID1234567890/view"
    sub = client.post(
        f"/api/edge/tasks/{tid}/submit",
        json={
            "attempt_id": att,
            "ep": "EP011-020",
            "drive_url": vid_url,
            "cover_url": cov_url,
            "caption_text": cap3,
            "reviewer_id": "05",
        },
        headers=hdr12,
    )
    assert sub.status_code == 200
    tile_id = sub.json()["tile_id"]
    assert client.get(f"/api/edge/review-tiles/{tile_id}", headers=hdr05).status_code == 200
    s3 = client.post(f"/api/edge/tasks/{tid}/start", headers=hdr12)
    assert s3.status_code == 200 and s3.json()["already_started"] is True and s3.json()["attempt_id"] == att

    # 5. Tile reassign & permission check (edit=403, self-review=403, review/master=200)
    assert client.post(f"/api/edge/review-tiles/{tile_id}/reassign", json={"reviewer_id": "07"}, headers=hdr12).status_code == 403
    assert client.post(f"/api/edge/review-tiles/{tile_id}/reassign", json={"reviewer_id": "12"}, headers=hdr01).status_code == 403
    reas = client.post(f"/api/edge/review-tiles/{tile_id}/reassign", json={"reviewer_id": "07", "reason": "05负载高转07"}, headers=hdr01)
    assert reas.status_code == 200 and reas.json()["reviewer_id"] == "07"

    # Pre-settlement validation checks: bogus account=400, full day=409, full account=409, same-drama account=409!
    assert client.post(f"/api/edge/review-tiles/{tile_id}/pass", json={"account": "not_in_roster_xyz"}, headers=hdr07).status_code == 400
    assert client.post(f"/api/edge/review-tiles/{tile_id}/pass", json={"date": today_str, "account": "acc_clean_target"}, headers=hdr07).status_code == 409
    assert client.post(f"/api/edge/review-tiles/{tile_id}/pass", json={"date": tomorrow_str, "account": "acc_full"}, headers=hdr07).status_code == 409
    assert client.post(f"/api/edge/review-tiles/{tile_id}/pass", json={"date": tomorrow_str, "account": "acc_same_drama"}, headers=hdr07).status_code == 409

    # Real auto-settlement pass by reviewer 07 — EVEN when reviewer mistakenly passes date=today (already full 42/42) & account="美区" (region placeholder),
    # backend MUST ignore the placeholder, roll past full today, and auto-pick tomorrow_str + real US account acc_clean_target!
    r_pass = client.post(
        f"/api/edge/review-tiles/{tile_id}/pass",
        json={"date": today_str, "account": "美区", "note": "07终审PASS：1080帧检无压字、音频-1.2dB"},
        headers=hdr07,
    )
    assert r_pass.status_code == 200
    settled = r_pass.json()["settled"]
    assert settled["date"] == tomorrow_str
    assert settled["account"] == "acc_clean_target"
    assert settled["drama"] == canonical_apostrophe_drama
    assert settled["episode_range"] == "EP11-20"
    assert settled["drama_title"] == f"{canonical_apostrophe_drama} EP11-20"
    assert settled["cover_link"] == cov_url
    assert settled["caption_text"] == cap3
    assert settled["review_note"] == "07终审PASS：1080帧检无压字、音频-1.2dB"

    with db_session(write=False) as conn:
        mt = conn.execute("SELECT * FROM manual_tasks WHERE id=?", (settled["manual_task_id"],)).fetchone()
        inv = conn.execute("SELECT * FROM inventory WHERE id=?", (settled["inventory_id"],)).fetchone()
        assert mt["date"] == tomorrow_str and mt["account"] == "acc_clean_target"
        assert mt["drama_title"] == f"{canonical_apostrophe_drama} EP11-20"
        assert mt["cover_link"] == cov_url and mt["has_cover"] == 1 and mt["has_copy"] == 1
        assert inv["drama"] == canonical_apostrophe_drama
        assert inv["episode_range"] == "EP11-20"
        assert inv["cover_url"] == cov_url
        assert inv["caption_text"] == cap3
        assert inv["review_note"] == "07终审PASS：1080帧检无压字、音频-1.2dB"
        assert "07终审PASS" not in inv["caption_text"]

    # Duplicate Drive file_id MUST be blocked across all history (HTTP 409)
    tid_dup = client.post("/api/edge/tasks", json={"drama": "Duplicate Test", "stage": "edit", "assigned_node_id": "12"}, headers=hdr01).json()["task"]["id"]
    att_dup = client.post(f"/api/edge/tasks/{tid_dup}/start", headers=hdr12).json()["attempt_id"]
    dup_tile = client.post(
        f"/api/edge/tasks/{tid_dup}/submit",
        json={
            "attempt_id": att_dup,
            "ep": "EP1-10",
            "drive_url": vid_url,
            "cover_url": cov_url,
            "caption_text": cap3,
            "reviewer_id": "05",
        },
        headers=hdr12,
    ).json()["tile_id"]
    r_dup_pass = client.post(f"/api/edge/review-tiles/{dup_tile}/pass", headers=hdr05)
    assert r_dup_pass.status_code == 409 and "DUPLICATE_DRIVE_FILE_ID" in r_dup_pass.json()["detail"]

    # 5b. Void the duplicate tile cleanly via edge void API (edit=403, review=200)
    assert client.post(f"/api/edge/review-tiles/{dup_tile}/void", headers=hdr12).status_code == 403
    r_void = client.post(f"/api/edge/review-tiles/{dup_tile}/void", json={"reason": "重复文件作废"}, headers=hdr05)
    assert r_void.status_code == 200
    assert all(t["id"] != dup_tile for t in r_void.json()["tiles"])

    # 6. Plugin caption match verification: GET /api/plugin/state returns BOTH task & exact 3-line caption inventory row!
    plug = client.get(
        "/api/plugin/state",
        params={"account": "acc_clean_target"},
        headers={"Authorization": f"Bearer {get_plugin_key()}"},
    )
    assert plug.status_code == 200
    p_data = plug.json()
    assert any(t["title"] == f"{canonical_apostrophe_drama} EP11-20" and t["cover_link"] == cov_url for t in p_data["tasks"])
    assert any(i["drama"] == canonical_apostrophe_drama and i["caption_text"] == cap3 for i in p_data["inventory"])

    # 2. Delivery Center today counts strictly reflect current date field (42/42 -> move 1 row out -> 41/41)
    boot_today = client.get("/api/bootstrap?lite=1", headers=admin_hdr).json()["counts"]
    assert boot_today["today_manual_tasks"] == 42
    assert boot_today["today_published_links"] == 42
    with db_session(write=False) as conn:
        one_today_id = conn.execute("SELECT id FROM manual_tasks WHERE date=? LIMIT 1", (today_str,)).fetchone()["id"]
    r_move = client.patch(f"/api/publish/manual-tasks/{one_today_id}", json={"date": day3_str}, headers=admin_hdr)
    assert r_move.status_code == 200
    boot_moved = client.get("/api/bootstrap?lite=1", headers=admin_hdr).json()["counts"]
    assert boot_moved["today_manual_tasks"] == 41
    assert boot_moved["today_published_links"] == 41

    # 3. Decoupled liveness: 12-min old heartbeat still online (<=15m); stale 30m heartbeat + fresh poll still online; >15m all channels offline
    now_utc = datetime.now(timezone.utc)
    t_12m = (now_utc - timedelta(minutes=12)).strftime("%Y-%m-%d %H:%M:%S")
    t_30m = (now_utc - timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S")
    t_20s = (now_utc - timedelta(seconds=20)).strftime("%Y-%m-%d %H:%M:%S")
    with db_session(write=True) as conn:
        conn.execute("UPDATE nodes SET last_heartbeat_at=?, last_poll_at=?, last_message_at=? WHERE id='05'", (t_12m, t_30m, t_30m))
        conn.execute("UPDATE nodes SET last_heartbeat_at=?, last_poll_at=?, last_message_at=? WHERE id='07'", (t_30m, t_20s, t_30m))
        conn.execute("UPDATE nodes SET last_heartbeat_at=?, last_poll_at=?, last_message_at=? WHERE id='12'", (t_30m, t_30m, t_30m))
    nodes_map = {n["id"]: n for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]}
    assert nodes_map["05"]["health"]["pollOk"] is True
    assert nodes_map["07"]["health"]["pollOk"] is True
    assert nodes_map["07"]["health"]["lastPollAt"] is not None
    assert nodes_map["07"]["health"]["lastMessageAt"] is not None
    assert nodes_map["07"]["health"]["onlineThresholdSec"] == 900
    assert nodes_map["12"]["health"]["pollOk"] is False


def test_v123_security_422_gates_force_start_and_tile_audit_logs(client: TestClient, monkeypatch):
    """Comprehensive v1.2.3 verification for all 4 production audit items:
    1. Master force-start fallback & poll.start_task_id recovery (unblocks stalled /start clients).
    2. Security: /api/storage/gdrive/edge-credentials returns 410 Gone, /gdrive/config hides secrets,
       and /api/plugin/state requires env MUSE_PLUGIN_KEY (fails closed 503 if unset, 401 on wrong key).
    3. Hard HTTP 422 settlement gates on BOTH /submit (final) and /pass (final) with clean rollback:
       empty drive/cover/caption, Drive folder links, <3-line caption, '合集' ep, ep mismatch vs title/caption,
       and full usable range (e.g. EP1-37).
    4. Immutable review_tile_audit_logs recording every creation, transition, reassignment, void, pass,
       and draft_message_sync event, plus guards preventing final-PASS / wrong-MIX draft mis-hits.
    """
    from app.db import db_session

    admin_hdr = _login_headers(client)

    def onboard(nid: str, role_key: str):
        r = client.post("/api/nodes/onboard", json={"node_id": nid, "role_key": role_key}, headers=admin_hdr)
        assert r.status_code == 200
        return {"Authorization": f"Bearer {r.json()['token']}"}

    hdr01 = onboard("01", "master")
    hdr05 = onboard("05", "review")
    hdr07 = onboard("07", "review")
    hdr09 = onboard("09", "edit")
    hdr12 = onboard("12", "edit")
    for hdr in (hdr01, hdr05, hdr07, hdr09, hdr12):
        assert client.post("/api/edge/heartbeat", json={"runner_version": "connector"}, headers=hdr).status_code == 200

    assert client.post("/api/publish/accounts", json={"handle": "clean_us_acc", "region": "美国", "daily_limit": 2}, headers=admin_hdr).status_code == 200

    # --- Item 2: Security hardening ---
    # 2a. /api/storage/gdrive/edge-credentials MUST return 410 Gone even for authenticated nodes
    r_ec = client.get("/api/storage/gdrive/edge-credentials", headers=hdr09)
    assert r_ec.status_code == 410
    assert "ENDPOINT_DECOMMISSIONED" in r_ec.json()["detail"]

    # 2b. Admin /api/storage/gdrive/config must NEVER expose plaintext client_secret or refresh_token
    r_gcfg = client.get("/api/storage/gdrive/config", headers=admin_hdr)
    assert r_gcfg.status_code == 200
    gcfg_body = r_gcfg.json()
    assert "client_secret" not in gcfg_body and "refresh_token" not in gcfg_body
    assert "has_secret" in gcfg_body and "has_refresh_token" in gcfg_body

    # 2c. Plugin key strictly from env MUSE_PLUGIN_KEY (401 on legacy/wrong key, 503 when unset, 200 on env key)
    assert client.get("/api/plugin/state?account=clean_us_acc", headers={"Authorization": "Bearer test-invalid-plugin-key-000"}).status_code == 401
    assert client.get("/api/plugin/state?account=clean_us_acc", headers={"Authorization": "Bearer test-plugin-key-v123"}).status_code == 200
    monkeypatch.delenv("MUSE_PLUGIN_KEY", raising=False)
    assert client.get("/api/plugin/state?account=clean_us_acc", headers={"Authorization": "Bearer test-plugin-key-v123"}).status_code == 503
    monkeypatch.setenv("MUSE_PLUGIN_KEY", "rotated-key-v123-xyz")
    assert client.get("/api/plugin/state?account=clean_us_acc", headers={"Authorization": "Bearer test-plugin-key-v123"}).status_code == 401
    assert client.get("/api/plugin/state?account=clean_us_acc", headers={"Authorization": "Bearer rotated-key-v123-xyz"}).status_code == 200

    # --- Item 1: Master force-start fallback & poll.start_task_id recovery ---
    tid09 = client.post(
        "/api/edge/tasks",
        json={"drama": "He Chose His Mistress, She Chose Her Crown EP001-060 MIX1 EP01-10", "stage": "edit", "assigned_node_id": "09"},
        headers=hdr01,
    ).json()["task"]["id"]
    # Editor cannot call force-start (403); Master succeeds & mints attempt_id (idempotent on repeat)
    assert client.post(f"/api/edge/tasks/{tid09}/force-start", headers=hdr09).status_code == 403
    r_fs1 = client.post(f"/api/edge/tasks/{tid09}/force-start", json={"reason": "09 start超时兜底"}, headers=hdr01)
    assert r_fs1.status_code == 200
    assert r_fs1.json()["already_started"] is False
    att09 = r_fs1.json()["attempt_id"]
    assert att09 and r_fs1.json()["task"]["status"] == "running"
    r_fs2 = client.post(f"/api/edge/tasks/{tid09}/force-start", headers=hdr01)
    assert r_fs2.status_code == 200 and r_fs2.json()["already_started"] is True and r_fs2.json()["attempt_id"] == att09

    # Node 12 can start its queued task via JSON-body POST /api/edge/poll with start_task_id
    tid12 = client.post(
        "/api/edge/tasks",
        json={"drama": "Betrayed Love EP001-040 MIX1 EP01-10", "stage": "edit", "assigned_node_id": "12"},
        headers=hdr01,
    ).json()["task"]["id"]
    r_p12 = client.post(
        "/api/edge/poll",
        json={"claim_task": False, "runner_version": "connector", "start_task_id": tid12},
        headers=hdr12,
    )
    assert r_p12.status_code == 200
    assert r_p12.json()["started_task"]["ok"] is True
    assert r_p12.json()["started_task"]["attempt_id"]
    assert client.get(f"/api/edge/tasks/{tid12}", headers=hdr12).json()["task"]["status"] == "running"

    # --- Item 3: Hard HTTP 422 gates on BOTH /submit (final) and /pass (final) ---
    good_vid = "https://drive.google.com/file/d/1eDzvGPJfXGVJ2jZYaamrrxz4Rmkcc_LD/view"
    good_cov = "https://drive.google.com/file/d/1wklMdI_MgFSI1yFwULhFGpm98RBrCOI6/view"
    folder_url = "https://drive.google.com/drive/folders/1klQicWYe8txzy3piTRP6QfJ7Smeroa8Y"
    good_cap = "EP1-10 | He chose his mistress, so she claimed the crown.\n#demodrama #shortdrama #revenge\nSearch He Chose His Mistress on DemoDrama"

    bad_submit_cases = [
        {"attempt_id": att09, "ep": "EP1-10", "drive_url": "", "cover_url": good_cov, "caption_text": good_cap},
        {"attempt_id": att09, "ep": "EP1-10", "drive_url": folder_url, "cover_url": good_cov, "caption_text": good_cap},
        {"attempt_id": att09, "ep": "EP1-10", "drive_url": good_vid, "cover_url": "", "caption_text": good_cap},
        {"attempt_id": att09, "ep": "EP1-10", "drive_url": good_vid, "cover_url": folder_url, "caption_text": good_cap},
        {"attempt_id": att09, "ep": "EP1-10", "drive_url": good_vid, "cover_url": good_cov, "caption_text": ""},
        {"attempt_id": att09, "ep": "EP1-10", "drive_url": good_vid, "cover_url": good_cov, "caption_text": "Only two lines\n#demodrama"},
        {"attempt_id": att09, "ep": "EP1-37", "drive_url": good_vid, "cover_url": good_cov, "caption_text": good_cap},
        {"attempt_id": att09, "ep": "EP11-20", "drive_url": good_vid, "cover_url": good_cov, "caption_text": good_cap},
        {
            "attempt_id": att09,
            "ep": "EP1-10",
            "drive_url": good_vid,
            "cover_url": good_cov,
            "caption_text": "EP11-20 | Mismatched caption line\n#demodrama #shortdrama\nSearch on DemoDrama",
        },
    ]
    for payload in bad_submit_cases:
        r_bad = client.post(f"/api/edge/tasks/{tid09}/submit", json=payload, headers=hdr09)
        assert r_bad.status_code == 422, f"Expected 422 for {payload}, got {r_bad.status_code}: {r_bad.text}"
    assert client.get("/api/review-tiles", headers=admin_hdr).json()["tiles"] == []

    # Valid final submit succeeds and logs 'created' audit entry
    r_ok_sub = client.post(
        f"/api/edge/tasks/{tid09}/submit",
        json={
            "attempt_id": att09,
            "ep": "EP01-10",
            "drive_url": good_vid,
            "cover_url": good_cov,
            "caption_text": good_cap,
            "reviewer_id": "05",
        },
        headers=hdr09,
    )
    assert r_ok_sub.status_code == 200
    tile09 = r_ok_sub.json()["tile_id"]

    # Also test hard 422 rollback on /pass (e.g. overriding drive_link with folder URL or ep with EP1-37)
    r_bad_pass1 = client.post(f"/api/edge/review-tiles/{tile09}/pass", json={"drive_link": folder_url}, headers=hdr05)
    assert r_bad_pass1.status_code == 422
    r_bad_pass2 = client.post(f"/api/edge/review-tiles/{tile09}/pass", json={"ep": "EP1-37"}, headers=hdr05)
    assert r_bad_pass2.status_code == 422
    # Confirm zero manual_tasks/inventory created and tile09 still intact!
    with db_session(write=False) as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM manual_tasks").fetchone()["c"] == 0
        assert conn.execute("SELECT COUNT(*) AS c FROM inventory").fetchone()["c"] == 0
        assert conn.execute("SELECT 1 FROM review_tiles WHERE id=?", (tile09,)).fetchone() is not None

    # --- Item 4: Reassign -> Rework -> Pass + Draft mis-hit guard + Audit Logs ---
    assert client.post(f"/api/edge/review-tiles/{tile09}/reassign", json={"reviewer_id": "07", "reason": "负载均衡"}, headers=hdr01).status_code == 200
    assert client.post(f"/api/edge/review-tiles/{tile09}/rework", json={"reason": "查核水印"}, headers=hdr07).status_code == 200
    r_fin_pass = client.post(f"/api/edge/review-tiles/{tile09}/pass", json={"note": "终审全项通过"}, headers=hdr07)
    assert r_fin_pass.status_code == 200
    assert r_fin_pass.json()["settled"]["drama_title"] == "He Chose His Mistress, She Chose Her Crown EP1-10"

    # Guard against draft_pass false-positive mis-hit: 12 opens MIX2 draft -> 05 sends MIX1 终审 PASS -> MIX2 draft MUST stay alive!
    r_d_open = client.post(
        "/api/edge/messages",
        json={"to_id": "05", "kind": "deliver", "content": f"05，请初审《Betrayed Love》MIX2 底稿（{tid12}）证据包。"},
        headers=hdr12,
    )
    assert r_d_open.status_code == 200 and r_d_open.json()["draft_review_sync"]["action"] == "draft_submitted"
    draft_tid = r_d_open.json()["draft_review_sync"]["tile_id"]
    r_mishit = client.post(
        "/api/edge/messages",
        json={"to_id": "12", "kind": "deliver", "content": "【05 终审结论：PASS】《Betrayed Love》MIX1 成片终审通过！"},
        headers=hdr05,
    )
    assert r_mishit.status_code == 200 and r_mishit.json()["draft_review_sync"] is None
    assert any(t["id"] == draft_tid for t in client.get("/api/review-tiles", headers=admin_hdr).json()["tiles"])

    # Query audit logs from both Admin and Edge endpoints (edit gets 403; master/reviewer get 200)
    assert client.get("/api/edge/review-tiles/audit-logs", headers=hdr09).status_code == 403
    edge_logs = client.get(f"/api/edge/review-tiles/audit-logs?tile_id={tile09}", headers=hdr01)
    assert edge_logs.status_code == 200
    actions = [l["action"] for l in reversed(edge_logs.json()["logs"])]
    assert actions == ["created", "reassigned", "rework", "passed"]
    admin_logs = client.get(f"/api/review-tiles/audit-logs?task_id={tid09}", headers=admin_hdr)
    assert admin_logs.status_code == 200 and len(admin_logs.json()["logs"]) == 4
    assert admin_logs.json()["logs"][0]["fromStatus"] == "rework"
    assert admin_logs.json()["logs"][0]["toStatus"] == "passed"
    assert admin_logs.json()["logs"][0]["actorId"] == "07"













def test_first_time_web_setup_flow(client: TestClient, monkeypatch):
    """When MUSE_ADMIN_PASSWORD is unset, first launch requires one-shot web setup and rejects repeat setup."""
    monkeypatch.delenv("MUSE_ADMIN_PASSWORD", raising=False)

    st = client.get("/api/auth/status")
    assert st.status_code == 200
    assert st.json()["setupRequired"] is True

    # Login before setup returns 409
    assert client.post("/api/auth/login", json={"password": "anything"}).status_code == 409

    # Short or mismatched passwords rejected
    assert client.post("/api/auth/setup", json={"password": "short", "confirm_password": "short"}).status_code == 400
    assert client.post("/api/auth/setup", json={"password": "strongpass123", "confirm_password": "otherpass123"}).status_code == 400

    # Valid one-shot setup succeeds and returns session token
    ok = client.post("/api/auth/setup", json={"password": "strongpass123", "confirm_password": "strongpass123"})
    assert ok.status_code == 200
    token = ok.json()["token"]
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200

    # Status now reports setupRequired=False, and repeat setup is locked with 403
    assert client.get("/api/auth/status").json()["setupRequired"] is False
    assert client.post("/api/auth/setup", json={"password": "anotherpass123", "confirm_password": "anotherpass123"}).status_code == 403

    # Subsequent login verifies against stored salted PBKDF2 hash
    client.cookies.clear()
    assert client.post("/api/auth/login", json={"password": "wrong"}).status_code == 401
    assert client.post("/api/auth/login", json={"password": "strongpass123"}).status_code == 200


def test_local_now_str_defaults_to_utc_plus_8(monkeypatch):
    """local_now_str() must return UTC+8 (Asia/Shanghai) even inside UTC containers with no TZ env."""
    from datetime import datetime, timedelta, timezone
    import app.db as db_mod

    monkeypatch.delenv("MUSE_TZ", raising=False)
    monkeypatch.delenv("TZ", raising=False)
    now_local = datetime.strptime(db_mod.local_now_str(), "%Y-%m-%d %H:%M:%S")
    expected = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)
    assert abs((expected - now_local).total_seconds()) < 5


def test_delete_node_guards_cleanup_and_token_revocation(client: TestClient):
    """Verify node deletion enforces master/task/tile guards, cleans pending tests, preserves ledger, and returns 403 on deleted tokens."""
    admin_hdr = _login_headers(client)

    n01 = client.post("/api/nodes/onboard", json={"node_id": "01", "role_key": "master"}, headers=admin_hdr).json()
    n05 = client.post("/api/nodes/onboard", json={"node_id": "05", "role_key": "review"}, headers=admin_hdr).json()
    n14 = client.post("/api/nodes/onboard", json={"node_id": "14", "role_key": "edit"}, headers=admin_hdr).json()
    hdr01 = {"Authorization": f"Bearer {n01['token']}"}
    hdr14 = {"Authorization": f"Bearer {n14['token']}"}

    # Unauthenticated delete rejected, non-existent node -> 404, master node -> 400
    client.cookies.clear()
    assert client.delete("/api/nodes/14").status_code == 401
    assert client.delete("/api/nodes/99", headers=admin_hdr).status_code == 404
    assert client.delete("/api/nodes/01", headers=admin_hdr).status_code == 400

    # Create a task assigned to 14 -> cannot delete while task is queued/running
    t_res = client.post(
        "/api/edge/tasks",
        json={"drama": "DeleteGuardDrama", "stage": "edit", "assigned_node_id": "14"},
        headers=hdr01,
    )
    assert t_res.status_code == 200
    tid = t_res.json()["task"]["id"]
    assert client.delete("/api/nodes/14", headers=admin_hdr).status_code == 409

    # Start & submit clip into review pool -> task is pending_review + review tile exists -> both 14 (producer) and 05 (reviewer) blocked
    st = client.post(f"/api/edge/tasks/{tid.replace('#', '%23')}/start", headers=hdr14)
    assert st.status_code == 200
    att = st.json()["attempt_id"]
    sub = client.post(
        f"/api/edge/tasks/{tid.replace('#', '%23')}/submit",
        json={
            "attempt_id": att,
            "ep": "EP1-10",
            "drive_url": "https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUvWxYz12345/view",
            "cover_url": "https://drive.google.com/file/d/1ZyXwVuTsRqPoNmLkJiHgFeDcBa54321/view",
            "caption_text": "EP1-10 | A twist nobody expected.\n#demodrama #shortdrama\nSearch DeleteGuardDrama on DemoDrama",
        },
        headers=hdr14,
    )
    assert sub.status_code == 200
    tile_id = sub.json()["tile_id"]
    assert client.delete("/api/nodes/14", headers=admin_hdr).status_code == 409
    assert client.delete("/api/nodes/05", headers=admin_hdr).status_code == 409

    # Pass review tile so task becomes 'done' and tile is cleared; also send a normal message + pending inbox test
    assert client.post(f"/api/review-tiles/{tile_id}/pass", headers=admin_hdr).status_code == 200
    msg_res = client.post(
        "/api/edge/messages",
        json={"to_id": "01", "kind": "deliver", "content": "14号历史生产交付记录"},
        headers=hdr14,
    )
    assert msg_res.status_code == 200
    hist_msg_id = msg_res.json()["id"]

    it_res = client.post("/api/nodes/14/inbox-test", headers=admin_hdr)
    assert it_res.status_code == 200
    pending_test_id = it_res.json()["test_message_id"]

    # Now delete 14 -> succeeds!
    del_res = client.delete("/api/nodes/14", headers=admin_hdr)
    assert del_res.status_code == 200
    assert del_res.json()["deleted_node_id"] == "14"
    assert del_res.json()["cleaned_pending_tests"] >= 1

    # Disappeared from /api/nodes and /api/bootstrap
    node_ids = [n["id"] for n in client.get("/api/nodes", headers=admin_hdr).json()["nodes"]]
    assert "14" not in node_ids
    boot_ids = [n["id"] for n in client.get("/api/bootstrap?lite=1", headers=admin_hdr).json()["agents"]]
    assert "14" not in boot_ids

    # Pending inbox test deleted, historical task & normal message preserved
    import app.db as db_mod
    with db_mod.db_session(write=False) as conn:
        assert conn.execute("SELECT 1 FROM messages WHERE id=?", (pending_test_id,)).fetchone() is None
        assert conn.execute("SELECT 1 FROM messages WHERE id=?", (hist_msg_id,)).fetchone() is not None
        assert conn.execute("SELECT status FROM tasks WHERE id=?", (tid,)).fetchone()["status"] == "done"

    # Deleted node's token returns 403 (never 500) across edge & infra endpoints
    for method, url in [
        ("GET", "/api/edge/identity"),
        ("GET", "/api/edge/skills"),
        ("POST", "/api/edge/poll"),
        ("POST", "/api/edge/heartbeat"),
        ("POST", "/api/agent/server-stats"),
    ]:
        resp = client.request(method, url, json={}, headers=hdr14) if method == "POST" else client.get(url, headers=hdr14)
        assert resp.status_code in (403, 404), f"{method} {url} returned {resp.status_code}"

    # Freed ID '14' can be re-onboarded cleanly with a brand-new token (old token still 403)
    re_14 = client.post("/api/nodes/onboard", json={"node_id": "14", "role_key": "supply"}, headers=admin_hdr)
    assert re_14.status_code == 200
    assert client.get("/api/edge/identity", headers=hdr14).status_code == 403
    assert client.get("/api/edge/identity", headers={"Authorization": f"Bearer {re_14.json()['token']}"}).status_code == 200
