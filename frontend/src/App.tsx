import React, { useEffect, useState } from 'react';
import { TopNav, type MainTab } from './components/TopNav';
import { LoginLockScreen } from './components/LoginLockScreen';
import { DispatchCanvas } from './components/dispatch/DispatchCanvas';
import { WorkspaceView, type WorkspaceDomain } from './components/workspace/WorkspaceView';
import { OnboardMuseModal } from './components/workspace/OnboardMuseModal';
import type { LiveSnapshotSummary } from './data/liveAdapter';
import { api, clearToken, getSavedToken } from './data/apiClient';
import type {
  AgentMessage,
  BackfillRecord,
  CollectionQuota,
  DeliveryFeedItem,
  ManualPublishTask,
  MuseAgent,
  QueueTask,
  ReviewTile,
  TikTokAccountInfo,
} from './types';

function nowTimeStr() {
  const d = new Date();
  return d.toTimeString().slice(0, 8);
}

export function App() {
  const [isAuthenticated, setIsAuthenticated] = useState<boolean>(() => Boolean(getSavedToken()));
  const [activeTab, setActiveTab] = useState<MainTab>(() => {
    try {
      const sp = new URLSearchParams(window.location.search);
      if (sp.has('gdrive') || sp.has('gdrive_error') || sp.has('gdrive_code')) return 'workspace';
      const tab = sp.get('tab');
      if (tab === 'workspace' || tab === 'dispatch') return tab;
      return 'dispatch';
    } catch {
      return 'dispatch';
    }
  });
  const [workspaceDomain, setWorkspaceDomain] = useState<WorkspaceDomain>(() => {
    try {
      const sp = new URLSearchParams(window.location.search);
      if (sp.has('gdrive') || sp.has('gdrive_error') || sp.has('gdrive_code')) return 'nodes';
      const dom = sp.get('domain');
      if (dom === 'queue' || dom === 'comms' || dom === 'assets' || dom === 'schedule' || dom === 'nodes') {
        return dom;
      }
      return 'queue';
    } catch {
      return 'queue';
    }
  });
  const [commsAgentFilter, setCommsAgentFilter] = useState<string | null>(() => {
    try {
      return new URLSearchParams(window.location.search).get('agent') || null;
    } catch {
      return null;
    }
  });

  // Persist current navigation tab/domain/channel in URL so browser refresh stays on the exact same view
  useEffect(() => {
    try {
      const sp = new URLSearchParams(window.location.search);
      if (sp.has('gdrive_code') || sp.has('gdrive_error')) return;
      sp.set('tab', activeTab);
      if (activeTab === 'workspace') {
        sp.set('domain', workspaceDomain);
        if (workspaceDomain === 'comms' && commsAgentFilter && commsAgentFilter !== 'ALL') {
          sp.set('agent', commsAgentFilter);
        } else {
          sp.delete('agent');
        }
        if (workspaceDomain !== 'nodes') {
          sp.delete('subtab');
        }
      } else {
        sp.delete('domain');
        sp.delete('agent');
        sp.delete('subtab');
      }
      const nextSearch = `?${sp.toString()}`;
      if (window.location.search !== nextSearch) {
        window.history.replaceState({}, '', `${window.location.pathname}${nextSearch}`);
      }
    } catch {
      // ignore history errors
    }
  }, [activeTab, workspaceDomain, commsAgentFilter]);

  const [agents, setAgents] = useState<MuseAgent[]>([]);
  const [feed, setFeed] = useState<DeliveryFeedItem[]>([]);
  const [tasks, setTasks] = useState<QueueTask[]>([]);
  const [messages, setMessages] = useState<AgentMessage[]>([]);
  const [manualTasks, setManualTasks] = useState<ManualPublishTask[]>([]);
  const [backfills, setBackfills] = useState<BackfillRecord[]>([]);
  const [tiktokAccounts, setTiktokAccounts] = useState<TikTokAccountInfo[]>([]);
  const [quotas, setQuotas] = useState<CollectionQuota[]>([]);
  const [reviewTiles, setReviewTiles] = useState<ReviewTile[]>([]);
  const [liveSnap, setLiveSnap] = useState<LiveSnapshotSummary | null>(null);
  const [showGlobalOnboard, setShowGlobalOnboard] = useState(false);
  const [quotaDone, setQuotaDone] = useState(0);
  const [quotaTotal, setQuotaTotal] = useState(0);
  const [adminName, setAdminName] = useState('Admin');

  const applyBootstrap = (data: any) => {
    if (!data) return;
    if (typeof data.adminName === 'string' && data.adminName.trim()) {
      setAdminName(data.adminName.trim());
    }
    if (Array.isArray(data.agents)) setAgents(data.agents);
    if (Array.isArray(data.feed)) setFeed(data.feed);
    if (Array.isArray(data.tasks)) setTasks(data.tasks);
    if (Array.isArray(data.reviewTiles)) setReviewTiles(data.reviewTiles);
    if (Array.isArray(data.messages)) setMessages(data.messages);
    if (Array.isArray(data.manualTasks)) setManualTasks(data.manualTasks);
    if (Array.isArray(data.backfills)) setBackfills(data.backfills);
    if (Array.isArray(data.accounts)) setTiktokAccounts(data.accounts);
    if (data.counts?.today_manual_tasks !== undefined) {
      setQuotaTotal(data.counts.today_manual_tasks);
    }
    if (data.counts?.today_published_links !== undefined) {
      setQuotaDone(data.counts.today_published_links);
    } else if (data.counts?.today_performance !== undefined) {
      setQuotaDone(data.counts.today_performance);
    }

    const allDocs: any[] = data.docs || [];
    const masterDoc = allDocs.find((d) => d.slug === '__master__');
    const ctrlDocs = allDocs
      .filter((d) => d.slug !== '__master__' && !['skilldoc', 'apidoc', 'onboard_prompt'].includes(d.slug))
      .map((d) => ({
        kind: d.kind === 'skill' ? 'skill' : 'rule',
        slug: d.slug,
        title: d.title,
        content: d.content,
        version: d.version,
        updated_at: d.updated_at,
        target_roles: d.target_roles || 'all',
      }));
    const findExtra = (slug: string) => {
      const f = allDocs.find((d) => d.slug === slug);
      return f ? { title: f.title, content: f.content, rev: String(f.version), at: f.updated_at } : undefined;
    };

    const quotasList = (data.dramas || []).slice(0, 24).map((dr: any) => ({
      drama: dr.drama,
      done: dr.quota_done || 0,
      target: dr.quota_target || 10,
      pct: Math.min(100, Math.round(((dr.quota_done || 0) / Math.max(1, dr.quota_target || 10)) * 100)),
      status: dr.status === '禁用' ? 'forbidden' : 'active',
    }));
    if (quotasList.length > 0) setQuotas(quotasList);

    setLiveSnap((prev) => ({
      ...(prev || ({} as LiveSnapshotSummary)),
      counts: data.counts || prev?.counts,
      agents: data.agents || prev?.agents || [],
      feed: data.feed || prev?.feed || [],
      tasks: data.tasks || prev?.tasks || [],
      messages: data.messages || prev?.messages || [],
      manualTasks: data.manualTasks || prev?.manualTasks || [],
      backfills: data.backfills || prev?.backfills || [],
      accounts: data.accounts || prev?.accounts || [],
      quotas: quotasList.length > 0 ? quotasList : prev?.quotas || [],
      catalogSample: data.catalog || prev?.catalogSample || [],
      inventorySample: data.inventory || prev?.inventorySample || [],
      manualDoc: masterDoc
        ? {
            version: masterDoc.version,
            content: masterDoc.content,
            updatedAt: masterDoc.updated_at || '',
            updatedBy: masterDoc.updated_by || 'Admin',
          }
        : prev?.manualDoc || null,
      manualRevisions: data.manualRevisions || prev?.manualRevisions || [],
      ctrlDocs: ctrlDocs.length > 0 ? ctrlDocs : prev?.ctrlDocs || [],
      extraDocs: {
        skilldoc: findExtra('skilldoc') || prev?.extraDocs?.skilldoc,
        apidoc: findExtra('apidoc') || prev?.extraDocs?.apidoc,
        onboard_prompt: findExtra('onboard_prompt') || prev?.extraDocs?.onboard_prompt,
      },
      issues: data.issues || prev?.issues || [],
      memoryBackups: data.memoryBackups || prev?.memoryBackups || [],
      hetzner: data.hetzner
        ? {
            cpuPct: data.hetzner.cpu_pct ?? 0,
            ffmpegCount: data.hetzner.ffmpeg_count ?? 0,
            memPct: Math.round(((data.hetzner.mem_used_gb ?? 1.1) / Math.max(1, data.hetzner.mem_total_gb ?? 64)) * 100),
            memUsedGb: data.hetzner.mem_used_gb ?? 1.1,
            memTotalGb: data.hetzner.mem_total_gb ?? 64,
            diskUsedGb: data.hetzner.disk_used_gb ?? 69,
            diskTotalGb: data.hetzner.disk_total_gb ?? 468,
            load1: data.hetzner.load1 ?? 0,
            ts: data.hetzner.recorded_at || '实时',
          }
        : prev?.hetzner || {
            cpuPct: 0,
            load1: 0,
            memPct: 0,
            memUsedGb: 0,
            memTotalGb: 0,
            diskUsedGb: 0,
            diskTotalGb: 0,
            ffmpegCount: 0,
            ts: '暂未上报',
          },
    }));
  };

  const refreshPublishing = React.useRef<(() => void) | null>(null);

  // Hydrate from live Pure Pull V1.2 Backend + lightweight debounced SSE live updates (zero lag)
  useEffect(() => {
    if (!isAuthenticated) return;
    let cancelled = false;
    let inFlight = false;
    let pendingFull = false;
    let pendingLite = false;
    let debounceTimer: number | null = null;

    const runSync = async (lite: boolean) => {
      if (inFlight) {
        if (lite) pendingLite = true;
        else pendingFull = true;
        return;
      }
      inFlight = true;
      try {
        const data = await api.bootstrap(lite);
        if (!cancelled) applyBootstrap(data);
      } catch (err: any) {
        if (String(err?.message || '').includes('未登录') || String(err?.message || '').includes('会话')) {
          clearToken();
          if (!cancelled) setIsAuthenticated(false);
        }
      } finally {
        inFlight = false;
        if (!cancelled && (pendingFull || pendingLite)) {
          const nextLite = !pendingFull;
          pendingFull = false;
          pendingLite = false;
          void runSync(nextLite);
        }
      }
    };

    const scheduleSync = (lite: boolean, delayMs: number = 350) => {
      if (cancelled) return;
      if (!lite) pendingFull = true;
      else pendingLite = true;
      if (debounceTimer !== null) return;
      debounceTimer = window.setTimeout(() => {
        debounceTimer = null;
        if (cancelled) return;
        const nextLite = !pendingFull;
        pendingFull = false;
        pendingLite = false;
        void runSync(nextLite);
      }, delayMs);
    };

    refreshPublishing.current = () => scheduleSync(false, 0);

    // Initial full hydration once
    void runSync(false);

    let es: EventSource | null = null;
    let sseOpenedOnce = false;
    try {
      es = new EventSource('/api/events', { withCredentials: true });
      const onLiteRefresh = () => scheduleSync(true, 400);
      const onFullRefresh = () => scheduleSync(false, 400);
      es.onopen = () => {
        if (sseOpenedOnce && !cancelled) scheduleSync(false, 200);
        sseOpenedOnce = true;
      };
      es.addEventListener('node_heartbeat', onLiteRefresh);
      es.addEventListener('node_updated', onLiteRefresh);
      es.addEventListener('node_deleted', onLiteRefresh);
      es.addEventListener('tile_updated', onLiteRefresh);
      es.addEventListener('task_updated', onLiteRefresh);
      es.addEventListener('message_created', () => scheduleSync(true, 150));
      es.addEventListener('state_changed', onFullRefresh);
      es.addEventListener('doc_updated', onFullRefresh);
    } catch {
      // ignore SSE errors
    }

    const onVisibility = () => {
      if (!cancelled && document.visibilityState === 'visible') {
        scheduleSync(true, 150);
      }
    };
    document.addEventListener('visibilitychange', onVisibility);
    const pollTimer = window.setInterval(() => {
      if (!cancelled && document.visibilityState === 'visible') {
        scheduleSync(true, 0);
      }
    }, 15000);

    return () => {
      cancelled = true;
      refreshPublishing.current = null;
      if (debounceTimer !== null) window.clearTimeout(debounceTimer);
      document.removeEventListener('visibilitychange', onVisibility);
      window.clearInterval(pollTimer);
      es?.close();
    };
  }, [isAuthenticated]);

  const handleMarkAuthorized = (agentId: string) => {
    api.authorizeNode(agentId).catch(() => {});
    setAgents((prev) =>
      prev.map((a) =>
        a.id === agentId
          ? {
              ...a,
              state: 'working',
              progress: 12,
              accentColor: '#60A5FA',
              name: `${a.id} · 剪 12%`,
              blockerNote: undefined,
              currentTaskTitle: 'Token 已确认 · 正在拉取队列下一部短剧',
              health: { ...a.health, workOk: true, freshOk: true, pid: 29104 },
            }
          : a
      )
    );
    setTasks((prev) =>
      prev.map((t) =>
        t.assignedMuseId === agentId && t.status === 'auth_blocked'
          ? { ...t, status: 'done', statusLabel: '已授权恢复' }
          : t
      )
    );
    setFeed((prev) => [
      {
        id: `df-${Date.now()}`,
        dotColor: '#10B981',
        title: `${agentId}号 Muse 已解卡`,
        subtitle: `${adminName} 亲口授权确认 · 已恢复拉单`,
        tag: '已恢复',
        tagColor: '#059669',
        tagBg: '#D1FAE5',
        timeAgo: '刚刚',
        category: 'done',
        fromMuseId: agentId,
      },
      ...prev,
    ]);
    setMessages((prev) => [
      {
        id: `msg-${Date.now()}`,
        fromId: adminName,
        fromLabel: `${adminName} · 指挥官`,
        toId: agentId,
        toLabel: `${agentId}号 Muse`,
        kind: 'broadcast',
        kindLabel: '授权确认',
        content: `已在 ${agentId} 号会话完成人工授权确认，控制面解除 AUTH_BLOCKED 门禁，允许继续 Pure Pull 拉单。`,
        timestamp: nowTimeStr(),
      },
      ...prev,
    ]);
  };

  const handleReassignTask = (agentId: string) => {
    api.reassignNode(agentId).catch(() => {});
    const idleNode = agents.find((a) => a.state === 'idle' && a.column !== 'review' && a.column !== 'master');
    const targetId = idleNode?.id || '16';
    const currentMaster = agents.find((a) => a.column === 'master');
    const masterId = currentMaster?.id || adminName;
    const masterLabel = currentMaster ? `${currentMaster.id} · 主脑` : `${adminName} · 指挥官`;
    setMessages((prev) => [
      {
        id: `msg-${Date.now()}`,
        fromId: masterId,
        fromLabel: masterLabel,
        toId: targetId,
        toLabel: `${targetId}号 Muse`,
        kind: 'dispatch',
        kindLabel: '换号重派',
        content: `原 ${agentId} 号在途任务已作废旧 attempt 并生成新 attempt_id，转派给空闲节点 ${targetId} 号接力。`,
        timestamp: nowTimeStr(),
      },
      ...prev,
    ]);
    setFeed((prev) => [
      {
        id: `df-${Date.now()}`,
        dotColor: '#3B82F6',
        title: `${agentId}号 → ${targetId}号 重派`,
        subtitle: '生成新 attempt_id · 防止旧回执覆盖',
        tag: '已重派',
        tagColor: '#2563EB',
        tagBg: '#DBEAFE',
        timeAgo: '刚刚',
        category: 'upload',
        fromMuseId: targetId,
      },
      ...prev,
    ]);
  };

  const handlePassReview = (taskId: string) => {
    api.passTaskReview(taskId).catch(() => {});
    const target = tasks.find((t) => t.id === taskId);
    setTasks((prev) =>
      prev.map((t) =>
        t.id === taskId
          ? { ...t, status: 'done', statusLabel: '已生成人工任务', stage: 'deliver', stageLabel: 'Drive 交付' }
          : t
      )
    );
    // Closed loop: Agent passes review -> auto-creates a pending ManualPublishTask for browser plugin!
    if (target) {
      setManualTasks((prev) => [
        {
          id: (prev[0]?.id || 332) + 1,
          date: '2026-12-09',
          account: tiktokAccounts[0]?.handle || '待分配账号',
          region: '美国',
          dramaTitle: `${target.drama} 合集 精剪`,
          hasCover: true,
          hasCopy: true,
          pluginStatus: 'waiting_plugin',
          publishStatus: '未提交',
          videoStatus: '待检',
          tiktokUrl: '',
          note: `由 ${target.id} 过检自动生成 · 等待插件读取上传`,
          driveFileId: `1x${target.drama.replace(/\s+/g, '')}`,
        },
        ...prev,
      ]);
    }
    setFeed((prev) => [
      {
        id: `df-${Date.now()}`,
        dotColor: '#10B981',
        title: target ? `${target.drama} · 已生成发布任务` : `${taskId} 已生成发布任务`,
        subtitle: 'CAS 终裁通过 · 已推入「人工任务」待插件上传',
        tag: '待发布',
        tagColor: '#059669',
        tagBg: '#D1FAE5',
        timeAgo: '刚刚',
        category: 'done',
        fromMuseId: target?.assignedMuseId,
        taskId,
      },
      ...prev,
    ]);
    setMessages((prev) => [
      {
        id: `msg-${Date.now()}`,
        fromId: target?.assignedMuseId || '19',
        fromLabel: `${target?.assignedMuseId || '19'} · 审核`,
        toId: 'Delivery',
        toLabel: '人工任务池',
        kind: 'review_pass',
        kindLabel: '生成发布任务',
        drama: target?.drama,
        taskId,
        content: `已通过 CAS 终裁校验并自动生成「人工任务」待插件拉取上传，等待人工发布后回填 TikTok 链接。`,
        timestamp: nowTimeStr(),
      },
      ...prev,
    ]);
  };

  const handleToggleVideoStatus = (taskId: number) => {
    api.toggleVideoStatus(taskId).catch(() => {});
    setManualTasks((prev) =>
      prev.map((t) => {
        if (t.id !== taskId) return t;
        const next = t.videoStatus === '正常' ? '异常' : t.videoStatus === '异常' ? '待检' : '正常';
        return { ...t, videoStatus: next };
      })
    );
  };

  const handleVoidTask = (taskId: string) => {
    api.voidTask(taskId).catch(() => {});
    const target = tasks.find((t) => t.id === taskId);
    setTasks((prev) => prev.filter((t) => t.id !== taskId));
    setFeed((prev) => [
      {
        id: `df-${Date.now()}`,
        dotColor: '#64748B',
        title: target ? `${target.drama} · 已作废` : `${taskId} 已作废`,
        subtitle: '状态与备注已双写清干净 · 阻止镜像复活',
        tag: '已作废',
        tagColor: '#475569',
        tagBg: '#E2E8F0',
        timeAgo: '刚刚',
        category: 'done',
      },
      ...prev,
    ]);
  };

  const handleSendBroadcast = async (targetId: string, content: string, replyToId?: number) => {
    try {
      const res = await api.sendBroadcast(targetId, content, replyToId);
      if (res?.message) {
        setMessages((prev) => [res.message, ...prev]);
      }
    } catch (err: any) {
      window.alert(err?.message || '指令发送失败，请检查网络或确认当前已指定主脑');
    }
  };

  const handlePassTile = (tileId?: string) => {
    const target = tileId
      ? reviewTiles.find((t) => t.id === tileId)
      : reviewTiles.find((t) => t.status === 'reviewing' || t.status === 'rework') || reviewTiles[0];
    if (!target) return;
    api.passReviewTile(target.id).then(() => {
      api.bootstrap(true).then(applyBootstrap).catch(() => {});
    }).catch((err: any) => {
      window.alert(err?.message || '审核通过失败，请检查是否有重复落账或排期冲突');
      api.bootstrap(true).then(applyBootstrap).catch(() => {});
    });

    const fallbackReviewer = agents.find((a) => a.column === 'review' && !a.disabled)?.id;
    const revId = target.reviewerId || fallbackReviewer || '';
    const revLabel = revId ? `${revId}号` : '审核组';

    // Remove the passed tile & promote the next waiting tile to reviewing!
    setReviewTiles((prev) => {
      const remaining = prev.filter((t) => t.id !== target.id);
      const nextWait = remaining.find((t) => t.status === 'waiting');
      if (!nextWait || !revId) return remaining;
      return remaining.map((t) =>
        t.id === nextWait.id
          ? { ...t, status: 'reviewing', reviewerId: revId }
          : t
      );
    });

    setFeed((prev) => [
      {
        id: `df-${Date.now()}`,
        dotColor: '#10B981',
        title: `${target.drama} ${target.ep}`,
        subtitle: `${target.producerId}号→${revLabel} 审片通过进入交付`,
        tag: '已过检',
        tagColor: '#059669',
        tagBg: '#D1FAE5',
        timeAgo: '刚刚',
        category: 'done',
        fromMuseId: revId || target.producerId,
      },
      ...prev.slice(0, 19),
    ]);
  };

  const handleReworkTile = (tileId?: string) => {
    const target = tileId
      ? reviewTiles.find((t) => t.id === tileId)
      : reviewTiles.find((t) => t.status === 'reviewing') || reviewTiles.find((t) => t.status === 'waiting');
    if (!target) return;
    api.reworkReviewTile(target.id).catch(() => {});

    const fallbackReviewer = agents.find((a) => a.column === 'review' && !a.disabled)?.id;
    const revId = target.reviewerId || fallbackReviewer || '';
    const revLabel = revId ? `${revId}号` : '审核组';

    setReviewTiles((prev) =>
      prev.map((t) =>
        t.id === target.id
          ? { ...t, status: 'rework', reviewerId: revId || undefined }
          : t
      )
    );
    setFeed((prev) => [
      {
        id: `df-${Date.now()}`,
        dotColor: '#EF4444',
        title: `${target.drama} ${target.ep} · 返工`,
        subtitle: `${revLabel}打回 ${target.producerId}号 · 保持连线加速返工`,
        tag: '返工中',
        tagColor: '#DC2626',
        tagBg: '#FEE2E2',
        timeAgo: '刚刚',
        category: 'blocked',
        fromMuseId: target.producerId,
      },
      ...prev.slice(0, 19),
    ]);
  };

  const handleOnboardAgent = async (newAgent: MuseAgent) => {
    try {
      const data = await api.bootstrap();
      applyBootstrap(data);
    } catch {
      setAgents((prev) => (prev.some((agent) => agent.id === newAgent.id) ? prev : [...prev, newAgent]));
    }
  };

  const handleToggleAgentDisabled = (agentId: string) => {
    const target = agents.find((a) => a.id === agentId);
    if (!target || target.column === 'master' || target.role === 'master') return;
    api.toggleNodeDisabled(agentId).catch(() => {});
    const nextDisabled = !target.disabled;
    setAgents((prev) =>
      prev.map((a) =>
        a.id === agentId
          ? {
              ...a,
              disabled: nextDisabled,
              state: nextDisabled ? 'idle' : 'working',
              health: {
                ...a.health,
                pollOk: !nextDisabled,
                workOk: !nextDisabled,
              },
              blockerNote: nextDisabled ? '已由管理员停用 · Token 暂停拉单' : undefined,
            }
          : a
      )
    );
    setFeed((prev) => [
      {
        id: `df-${Date.now()}`,
        dotColor: nextDisabled ? '#64748B' : '#10B981',
        title: `${agentId}号 Muse ${nextDisabled ? '已停用下线' : '已恢复上线'}`,
        subtitle: nextDisabled ? '已暂停 Pure Pull 派单与轮询凭证' : '已恢复拉单权限，等待下一轮心跳',
        tag: nextDisabled ? '已停用' : '已恢复',
        tagColor: nextDisabled ? '#475569' : '#059669',
        tagBg: nextDisabled ? '#E2E8F0' : '#D1FAE5',
        timeAgo: '刚刚',
        category: nextDisabled ? 'blocked' : 'done',
        fromMuseId: agentId,
      },
      ...prev.slice(0, 19),
    ]);
  };

  const handleDeleteAgent = async (agentId: string) => {
    await api.deleteNode(agentId);
    setAgents((prev) => prev.filter((a) => a.id !== agentId));
    setFeed((prev) => [
      {
        id: `df-${Date.now()}`,
        dotColor: '#EF4444',
        title: `${agentId}号 Muse 节点已删除`,
        subtitle: '凭证已永久吊销 · 编号已释放 · 历史任务与消息账本保留',
        tag: '已删除',
        tagColor: '#DC2626',
        tagBg: '#FEE2E2',
        timeAgo: '刚刚',
        category: 'blocked',
        fromMuseId: agentId,
      },
      ...prev.slice(0, 19),
    ]);
    api.bootstrap(true).then(applyBootstrap).catch(() => {});
  };

  const handleRotateAgentToken = async (agentId: string): Promise<string> => {
    try {
      const res = await api.rotateNodeToken(agentId);
      return res.token;
    } catch {
      const chars = 'abcdef0123456789';
      let rand = '';
      for (let i = 0; i < 28; i++) rand += chars[Math.floor(Math.random() * chars.length)];
      return `muse_tk_${agentId}_${rand}`;
    }
  };

  const handleChangeAgentRole = async (agentId: string, newRole: 'edit' | 'supply' | 'review') => {
    const target = agents.find((a) => a.id === agentId);
    if (target && (target.column === 'master' || target.role === 'master')) return;
    const res = await api.changeNodeRole(agentId, newRole);
    const updatedNode = res?.node;
    const roleLabel = newRole === 'review' ? '审核' : newRole === 'supply' ? '供料' : '剪辑';
    const mappedRole = newRole === 'review' ? 'review' : 'edit';
    const column = newRole === 'review' ? 'review' : Number(agentId) % 2 === 0 ? 'exec_left' : 'exec_right';
    const accentColor =
      newRole === 'review' ? '#8B5CF6' : newRole === 'supply' ? '#F59E0B' : '#3B82F6';
    setAgents((prev) =>
      prev.map((a) =>
        a.id === agentId
          ? updatedNode || {
              ...a,
              role: mappedRole,
              roleLabel,
              column,
              accentColor,
              name: `${a.id} · ${roleLabel}${a.state === 'working' ? ` ${a.progress}%` : ''}`,
            }
          : a
      )
    );
    setFeed((prev) => [
      {
        id: `df-${Date.now()}`,
        dotColor: accentColor,
        title: `${agentId}号 岗位调整为「${roleLabel}」`,
        subtitle: '调度台拓扑与 Pure Pull 队列过滤规则已同步更新',
        tag: '已换岗',
        tagColor: '#2563EB',
        tagBg: '#DBEAFE',
        timeAgo: '刚刚',
        category: 'done',
        fromMuseId: agentId,
      },
      ...prev.slice(0, 19),
    ]);
  };

  const handlePromoteMaster = async (
    agentId: string,
    payload: {
      demote_old_master_to: 'edit' | 'supply' | 'review';
      in_flight_action: 'requeue' | 'abort';
      force_offline: boolean;
    }
  ) => {
    const res = await api.promoteMaster(agentId, payload);
    const demoteLabel =
      payload.demote_old_master_to === 'review'
        ? '审核'
        : payload.demote_old_master_to === 'supply'
          ? '供料'
          : '剪辑';
    setAgents((prev) =>
      prev.map((a) => {
        if (a.id === agentId && res.new_master) return res.new_master;
        if (res.old_master && a.id === res.old_master.id) return res.old_master;
        return {
          ...a,
          identitySync: a.identitySync
            ? { ...a.identitySync, roleVersion: res.org_version, status: a.identitySync.needsRunnerUpgrade ? 'legacy_runner' : 'pending' }
            : a.identitySync,
        };
      })
    );
    setFeed((prev) => [
      {
        id: `df-${Date.now()}`,
        dotColor: '#EF4444',
        title: `主脑交接：${res.old_master ? `${res.old_master.id}号 → ` : ''}${agentId}号 接任主脑`,
        subtitle: `组织版本 v${res.org_version} · 原主脑转${demoteLabel} · 全员同步中`,
        tag: '主脑交接',
        tagColor: '#DC2626',
        tagBg: '#FEE2E2',
        timeAgo: '刚刚',
        category: 'done',
        fromMuseId: agentId,
      },
      ...prev.slice(0, 19),
    ]);
    return res;
  };

  const handleUnlock = (_remember: boolean) => {
    setIsAuthenticated(true);
  };

  const handleLock = () => {
    api.logout().catch(() => {});
    clearToken();
    setIsAuthenticated(false);
  };

  const openCommsForAgent = (agentId: string) => {
    setCommsAgentFilter(agentId);
    setWorkspaceDomain('comms');
    setActiveTab('workspace');
  };

  if (!isAuthenticated) {
    return <LoginLockScreen onUnlock={handleUnlock} />;
  }

  return (
    <div className="flex h-screen w-screen flex-col overflow-hidden">
      <TopNav activeTab={activeTab} onTabChange={setActiveTab} onLock={handleLock} adminName={adminName} />

      {activeTab === 'dispatch' ? (
        <DispatchCanvas
          agents={agents}
          adminName={adminName}
          feed={feed}
          messages={messages}
          reviewTiles={reviewTiles}
          queueWaitingCount={tasks.filter((t) => t.status === 'queued').length}
          quotaDone={quotaDone}
          quotaTotal={quotaTotal}
          rawPoolCount={liveSnap?.counts.catalog_us || 0}
          finishedCount={liveSnap?.counts.inventory || 0}
          onOpenWorkspace={() => {
            setWorkspaceDomain('schedule');
            setActiveTab('workspace');
          }}
          onOpenCommsForAgent={openCommsForAgent}
          onSendToMaster={(content) => handleSendBroadcast('master', content)}
          onMarkAuthorized={handleMarkAuthorized}
          onReassignTask={handleReassignTask}
          onPassTile={handlePassTile}
          onReworkTile={handleReworkTile}
          onOpenOnboard={() => setShowGlobalOnboard(true)}
        />
      ) : (
        <WorkspaceView
          agents={agents}
          adminName={adminName}
          tasks={tasks}
          reviewTiles={reviewTiles}
          messages={messages}
          quotas={quotas}
          manualTasks={manualTasks}
          backfills={backfills}
          tiktokAccounts={tiktokAccounts}
          liveSnap={liveSnap}
          quotaDone={quotaDone}
          quotaTotal={quotaTotal}
          initialDomain={workspaceDomain}
          initialCommsAgent={commsAgentFilter}
          onDomainChange={setWorkspaceDomain}
          onCommsAgentChange={setCommsAgentFilter}
          onPassReview={handlePassReview}
          onPassTile={handlePassTile}
          onReworkTile={handleReworkTile}
          onVoidTask={handleVoidTask}
          onMarkAuthorized={handleMarkAuthorized}
          onSendBroadcast={handleSendBroadcast}
          onPublishingChanged={() => refreshPublishing.current?.()}
          onToggleVideoStatus={handleToggleVideoStatus}
          onOnboardAgent={handleOnboardAgent}
          onToggleAgentDisabled={handleToggleAgentDisabled}
          onDeleteAgent={handleDeleteAgent}
          onRotateAgentToken={handleRotateAgentToken}
          onChangeAgentRole={handleChangeAgentRole}
          onPromoteMaster={handlePromoteMaster}
        />
      )}

      {showGlobalOnboard && (
        <OnboardMuseModal
          existingAgents={agents}
          adminName={adminName}
          onClose={() => setShowGlobalOnboard(false)}
          onCompleteOnboard={(newAgent) => {
            handleOnboardAgent(newAgent);
            setShowGlobalOnboard(false);
          }}
        />
      )}
    </div>
  );
}

export default App;
