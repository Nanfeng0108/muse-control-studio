import React, { useEffect, useState } from 'react';
import { CheckCircle2, Copy, ExternalLink, Plus, X } from 'lucide-react';
import type { CollectionQuota } from '../../types';
import type { LiveSnapshotSummary } from '../../data/liveAdapter';
import { api } from '../../data/apiClient';

interface AssetsInventoryViewProps {
  quotas: CollectionQuota[];
  liveSnap?: LiveSnapshotSummary | null;
}

export const AssetsInventoryView: React.FC<AssetsInventoryViewProps> = ({ quotas, liveSnap }) => {
  const [subTab, setSubTab] = useState<'catalog' | 'inventory' | 'quotas'>('catalog');
  const [search, setSearch] = useState('');
  const [gradeFilter, setGradeFilter] = useState<string>('ALL');
  const [toast, setToast] = useState<string | null>(null);
  const [showImportModal, setShowImportModal] = useState(false);
  const [batchText, setBatchText] = useState('');
  const [importing, setImporting] = useState(false);
  const PAGE_SIZE = 80;
  const [regionFilter, setRegionFilter] = useState<'US' | 'ALL'>('US');
  const [catalogPage, setCatalogPage] = useState(0);
  const [catalogRows, setCatalogRows] = useState<any[]>(liveSnap?.catalogSample || []);
  const [catalogTotal, setCatalogTotal] = useState(liveSnap?.counts.catalog_us || 0);
  const [catalogLoading, setCatalogLoading] = useState(false);

  const [invPage, setInvPage] = useState(0);
  const [invRows, setInvRows] = useState<any[]>(liveSnap?.inventorySample || []);
  const [invTotal, setInvTotal] = useState(liveSnap?.counts.inventory || 0);
  const [invLoading, setInvLoading] = useState(false);
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [reloadTick, setReloadTick] = useState(0);

  useEffect(() => {
    const t = window.setTimeout(() => {
      setDebouncedSearch(search);
      setCatalogPage(0);
      setInvPage(0);
    }, 220);
    return () => window.clearTimeout(t);
  }, [search]);

  useEffect(() => {
    if (subTab !== 'catalog') return;
    let cancelled = false;
    setCatalogLoading(true);
    api
      .listCatalog({
        region: regionFilter,
        grade: gradeFilter,
        q: debouncedSearch,
        limit: PAGE_SIZE,
        offset: catalogPage * PAGE_SIZE,
      })
      .then((res) => {
        if (cancelled) return;
        setCatalogRows(res.items || []);
        setCatalogTotal(res.filtered_total ?? res.total ?? 0);
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setCatalogLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [subTab, regionFilter, gradeFilter, debouncedSearch, catalogPage, reloadTick]);

  useEffect(() => {
    if (subTab !== 'inventory') return;
    let cancelled = false;
    setInvLoading(true);
    api
      .listInventory({
        q: debouncedSearch,
        limit: PAGE_SIZE,
        offset: invPage * PAGE_SIZE,
      })
      .then((res) => {
        if (cancelled) return;
        setInvRows(res.items || []);
        setInvTotal(res.filtered_total ?? res.total ?? 0);
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setInvLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [subTab, debouncedSearch, invPage, reloadTick]);

  const catalogTotalPages = Math.max(1, Math.ceil(catalogTotal / PAGE_SIZE));
  const invTotalPages = Math.max(1, Math.ceil(invTotal / PAGE_SIZE));

  const handleBatchImport = async (e: React.FormEvent) => {
    e.preventDefault();
    const lines = batchText
      .split('\n')
      .map((l) => l.trim())
      .filter(Boolean);
    const items = lines.map((line, idx) => {
      const parts = line.split(/[,\t|，]/).map((p) => p.trim());
      if (parts.length === 1) {
        return { cid: `CID-${Date.now().toString().slice(-5)}-${idx + 1}`, title: parts[0], region: 'US', grade: 'A', episodes: 60 };
      }
      return {
        cid: parts[0],
        title: parts[1] || parts[0],
        grade: (parts[2] || 'A').toUpperCase(),
        episodes: parseInt(parts[3] || '0', 10) || 0,
        region: 'US',
      };
    });
    if (items.length === 0) return;
    setImporting(true);
    try {
      const res = await api.upsertCatalog(items);
      setShowImportModal(false);
      setBatchText('');
      setReloadTick((n) => n + 1);
      setToast(`已导入 ${res.inserted} 部原片剧单`);
      setTimeout(() => setToast(null), 2600);
    } catch (err: any) {
      setToast(err?.message || '导入失败');
      setTimeout(() => setToast(null), 2600);
    } finally {
      setImporting(false);
    }
  };

  const copyText = (txt: string, label: string) => {
    navigator.clipboard?.writeText(txt);
    setToast(`已复制 ${label}`);
    setTimeout(() => setToast(null), 2200);
  };

  return (
    <section className="neu-raised flex h-full min-w-0 flex-1 flex-col gap-3 rounded-[28px] p-4">
      {/* Compact Single Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <div className="neu-inset flex h-[32px] items-center gap-0.5 rounded-full p-0.5 text-[12px]">
            <button
              type="button"
              onClick={() => setSubTab('catalog')}
              className={`cursor-pointer rounded-full px-3 py-1 transition-all ${
                subTab === 'catalog' ? 'neu-soft font-bold text-rose-500' : 'font-semibold text-slate-500'
              }`}
            >
              原片剧单 ({liveSnap?.counts.catalog_us?.toLocaleString() ?? 0} 美区)
            </button>
            <button
              type="button"
              onClick={() => setSubTab('inventory')}
              className={`cursor-pointer rounded-full px-3 py-1 transition-all ${
                subTab === 'inventory' ? 'neu-soft font-bold text-rose-500' : 'font-semibold text-slate-500'
              }`}
            >
              成片库存 ({liveSnap?.counts.inventory ?? 0})
            </button>
            <button
              type="button"
              onClick={() => setSubTab('quotas')}
              className={`cursor-pointer rounded-full px-3 py-1 transition-all ${
                subTab === 'quotas' ? 'neu-soft font-bold text-rose-500' : 'font-semibold text-slate-500'
              }`}
            >
              合集监控 ({liveSnap?.counts.dramas ?? 0})
            </button>
          </div>

          {subTab === 'catalog' && (
            <>
              <div className="neu-inset flex h-[30px] items-center gap-0.5 rounded-full p-0.5 text-[11px]">
                <button
                  type="button"
                  onClick={() => {
                    setRegionFilter('US');
                    setCatalogPage(0);
                  }}
                  className={`cursor-pointer rounded-full px-2.5 py-0.5 ${
                    regionFilter === 'US' ? 'neu-soft font-bold text-slate-900' : 'text-slate-500'
                  }`}
                >
                  仅美区
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setRegionFilter('ALL');
                    setCatalogPage(0);
                  }}
                  className={`cursor-pointer rounded-full px-2.5 py-0.5 ${
                    regionFilter === 'ALL' ? 'neu-soft font-bold text-slate-900' : 'text-slate-500'
                  }`}
                >
                  全库 ({liveSnap?.counts.catalog?.toLocaleString() ?? 0})
                </button>
              </div>
              <div className="neu-inset flex h-[30px] items-center gap-0.5 rounded-full p-0.5 text-[11px]">
                {['ALL', 'S', 'A', 'B', 'C'].map((g) => (
                  <button
                    key={g}
                    type="button"
                    onClick={() => {
                      setGradeFilter(g);
                      setCatalogPage(0);
                    }}
                    className={`cursor-pointer rounded-full px-2.5 py-0.5 ${
                      gradeFilter === g ? 'neu-soft font-bold text-slate-900' : 'text-slate-500'
                    }`}
                  >
                    {g === 'ALL' ? '全评级' : `${g}级`}
                  </button>
                ))}
              </div>
            </>
          )}
        </div>

        <div className="flex items-center gap-2">
          {toast && (
            <span className="flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-1 text-[11px] font-bold text-emerald-700">
              <CheckCircle2 className="h-3 w-3" /> {toast}
            </span>
          )}
          {subTab === 'catalog' && (
            <button
              type="button"
              onClick={() => setShowImportModal(true)}
              className="neu-coral flex h-[30px] cursor-pointer items-center gap-1 rounded-full px-3.5 text-[11px] font-bold text-white"
            >
              <Plus className="h-3.5 w-3.5" />
              导入原片剧单
            </button>
          )}
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜索剧名 / 中文名 / CID..."
            className="neu-inset h-[30px] w-[220px] rounded-full px-3.5 text-[11px] text-slate-700 placeholder:text-slate-400 outline-none"
          />
        </div>
      </div>

      {/* ==================== TAB 1: 原片剧单 (catalog) ==================== */}
      {subTab === 'catalog' && (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="grid grid-cols-12 items-center gap-2 border-b border-slate-200/80 px-3 pb-2 text-[11px] font-bold text-slate-400">
            <span className="col-span-1">序号/日期</span>
            <span className="col-span-4">剧名 / 中文名</span>
            <span className="col-span-2">题材标签</span>
            <span className="col-span-1 text-center">评级/类型</span>
            <span className="col-span-3">COLLECTION_ID（点击复制）</span>
            <span className="col-span-1 text-right">剪辑状态</span>
          </div>

          <div className="thin-scroll mt-1.5 flex flex-1 flex-col gap-1.5 overflow-y-auto pr-0.5">
            {catalogLoading && catalogRows.length === 0 ? (
              <div className="flex flex-1 items-center justify-center text-[12px] text-slate-400">加载中...</div>
            ) : (
              catalogRows.map((c) => (
              <div
                key={c.id}
                className="neu-soft grid h-[44px] shrink-0 grid-cols-12 items-center gap-2 rounded-[12px] px-3 text-[12px]"
              >
                <div className="col-span-1 leading-tight">
                  <div className="font-mono text-[11px] font-bold text-slate-500">#{c.seq}</div>
                  <div className="text-[10px] text-slate-400">{c.entry_date || '—'}</div>
                </div>
                <div className="col-span-4 min-w-0 leading-tight">
                  <div className="flex items-center gap-1.5">
                    <span className="truncate font-bold text-slate-800">{c.title}</span>
                    {c.is_hot ? (
                      <span className="shrink-0 rounded bg-rose-100 px-1 py-[1px] text-[9px] font-bold text-rose-600">
                        热播
                      </span>
                    ) : null}
                  </div>
                  <div className="truncate text-[10px] text-slate-400">{c.zh_title || c.region}</div>
                </div>
                <div className="col-span-2 truncate text-[11px] text-indigo-600">
                  {c.theme || '—'}
                </div>
                <div className="col-span-1 flex items-center justify-center gap-1">
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-extrabold ${
                      c.grade === 'S'
                        ? 'bg-amber-100 text-amber-700'
                        : c.grade === 'A'
                          ? 'bg-blue-100 text-blue-700'
                          : 'bg-slate-200 text-slate-600'
                    }`}
                  >
                    {c.grade || '—'}
                  </span>
                  <span className="truncate text-[10px] text-slate-500">{c.drama_type || ''}</span>
                </div>
                <div className="col-span-3 flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => copyText(c.collection_id, `CID ${c.collection_id}`)}
                    className="neu-inset flex cursor-pointer items-center gap-1.5 rounded-full px-2.5 py-0.5 font-mono text-[11px] text-slate-600 hover:text-blue-600"
                  >
                    <span>{c.collection_id}</span>
                    <Copy className="h-2.5 w-2.5" />
                  </button>
                </div>
                <div className="col-span-1 text-right">
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                      c.cut_status === '已剪'
                        ? 'bg-emerald-100 text-emerald-700'
                        : 'bg-slate-100 text-slate-500'
                    }`}
                  >
                    {c.cut_status || '未剪'}
                  </span>
                </div>
              </div>
              ))
            )}
            {catalogTotalPages > 1 && (
              <div className="flex items-center justify-center gap-2.5 py-2.5 text-[11.5px]">
                <button
                  type="button"
                  disabled={catalogPage === 0}
                  onClick={() => setCatalogPage((p) => Math.max(0, p - 1))}
                  className="neu-soft cursor-pointer rounded-full px-3.5 py-1 font-bold text-slate-700 hover:text-rose-500 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  上一页
                </button>
                <span className="font-mono font-semibold text-slate-500">
                  第 {catalogPage + 1} / {catalogTotalPages} 页（共 {catalogTotal.toLocaleString()} 部）
                </span>
                <button
                  type="button"
                  disabled={catalogPage + 1 >= catalogTotalPages}
                  onClick={() => setCatalogPage((p) => Math.min(catalogTotalPages - 1, p + 1))}
                  className="neu-soft cursor-pointer rounded-full px-3.5 py-1 font-bold text-slate-700 hover:text-rose-500 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  下一页
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {/* ==================== TAB 2: 成片库存 (inventory) ==================== */}
      {subTab === 'inventory' && (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="grid grid-cols-12 items-center gap-2 border-b border-slate-200/80 px-3 pb-2 text-[11px] font-bold text-slate-400">
            <span className="col-span-3">剧名</span>
            <span className="col-span-3">成片名称 / 集数</span>
            <span className="col-span-2 text-center">时长 / 原片秒</span>
            <span className="col-span-1 text-center">状态</span>
            <span className="col-span-1 text-center">封/文</span>
            <span className="col-span-2 text-right">Drive 链接</span>
          </div>

          <div className="thin-scroll mt-1.5 flex flex-1 flex-col gap-1.5 overflow-y-auto pr-0.5">
            {invLoading && invRows.length === 0 ? (
              <div className="flex flex-1 items-center justify-center text-[12px] text-slate-400">加载中...</div>
            ) : (
              invRows.map((inv) => (
              <div
                key={inv.id}
                className="neu-soft grid h-[44px] shrink-0 grid-cols-12 items-center gap-2 rounded-[12px] px-3 text-[12px]"
              >
                <div className="col-span-3 truncate font-bold text-slate-800">{inv.drama}</div>
                <div className="col-span-3 min-w-0 leading-tight">
                  <div className="truncate font-semibold text-slate-700">{inv.name}</div>
                  <div className="text-[10px] text-slate-400">
                    {inv.type} · {inv.episodes}
                  </div>
                </div>
                <div className="col-span-2 text-center font-mono text-[11px] text-slate-600">
                  {inv.duration ? `${Math.round(inv.duration)}s` : '—'} /{' '}
                  {inv.source_secs ? `${Math.round(inv.source_secs)}s` : '—'}
                </div>
                <div className="col-span-1 text-center">
                  <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-700">
                    {inv.status || '已过检'}
                  </span>
                </div>
                <div className="col-span-1 text-center text-[10px] font-bold text-emerald-700">
                  {inv.cover || '有'} / {inv.caption || '有'}
                </div>
                <div className="col-span-2 flex items-center justify-end gap-1.5">
                  {inv.res_link ? (
                    <>
                      <button
                        type="button"
                        onClick={() => copyText(inv.res_link, 'Drive 链接')}
                        className="neu-inset flex cursor-pointer items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold text-slate-600 hover:text-blue-600"
                      >
                        <Copy className="h-2.5 w-2.5" /> 复制
                      </button>
                      <a
                        href={inv.res_link}
                        target="_blank"
                        rel="noreferrer"
                        className="neu-soft flex h-6 w-6 items-center justify-center rounded-full text-blue-600"
                        title="打开 Drive"
                      >
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    </>
                  ) : (
                    <span className="text-[10px] text-slate-400">—</span>
                  )}
                </div>
              </div>
              ))
            )}
            {invTotalPages > 1 && (
              <div className="flex items-center justify-center gap-2.5 py-2.5 text-[11.5px]">
                <button
                  type="button"
                  disabled={invPage === 0}
                  onClick={() => setInvPage((p) => Math.max(0, p - 1))}
                  className="neu-soft cursor-pointer rounded-full px-3.5 py-1 font-bold text-slate-700 hover:text-rose-500 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  上一页
                </button>
                <span className="font-mono font-semibold text-slate-500">
                  第 {invPage + 1} / {invTotalPages} 页（共 {invTotal.toLocaleString()} 条）
                </span>
                <button
                  type="button"
                  disabled={invPage + 1 >= invTotalPages}
                  onClick={() => setInvPage((p) => Math.min(invTotalPages - 1, p + 1))}
                  className="neu-soft cursor-pointer rounded-full px-3.5 py-1 font-bold text-slate-700 hover:text-rose-500 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  下一页
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {/* ==================== TAB 3: 合集监控 (dramas) ==================== */}
      {subTab === 'quotas' && (
        <div className="thin-scroll grid flex-1 grid-cols-2 gap-3 overflow-y-auto pr-1">
          {quotas.map((q) => (
            <div key={q.id} className="neu-soft flex flex-col justify-between gap-2 rounded-2xl p-4">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="truncate text-[13px] font-bold text-slate-900">{q.drama}</div>
                  <div className="text-[11px] text-slate-500">
                    {q.cid} · {q.episodes} · 总时长 {q.cutSec}s
                  </div>
                </div>
                <span
                  className={`shrink-0 rounded-full px-2.5 py-0.5 text-[11px] font-bold ${
                    q.pct >= 100 ? 'bg-rose-100 text-rose-600' : 'bg-amber-100 text-amber-700'
                  }`}
                >
                  {q.pct >= 100 ? `超标 ${q.pct}%` : `${q.pct}%`}
                </span>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200">
                <div
                  className={`h-full rounded-full ${q.pct >= 100 ? 'bg-rose-500' : 'bg-amber-400'}`}
                  style={{ width: `${Math.min(q.pct, 100)}%` }}
                />
              </div>
            </div>
          ))}
        </div>
      )}
      {showImportModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/20 p-6 backdrop-blur-[2px]">
          <form
            onSubmit={handleBatchImport}
            className="neu-raised flex w-full max-w-[620px] flex-col gap-3.5 rounded-[28px] p-6"
          >
            <div className="flex items-center justify-between">
              <span className="text-[15px] font-extrabold text-slate-900">新增 / 批量导入原片剧单</span>
              <button
                type="button"
                onClick={() => setShowImportModal(false)}
                className="neu-soft flex h-7 w-7 cursor-pointer items-center justify-center rounded-full text-slate-500"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
            <p className="text-[12px] leading-relaxed text-slate-500">
              每行一条，格式：<code className="font-mono text-slate-700">CID, 剧名, 分级(S/A/B), 集数</code>（也可只填剧名，系统自动生成 CID）。
            </p>
            <textarea
              rows={8}
              required
              value={batchText}
              onChange={(e) => setBatchText(e.target.value)}
              placeholder={"10001, Queen of Beasts, S, 80\n10002, Hidden Heir, A, 65"}
              className="neu-inset w-full resize-none rounded-2xl p-3.5 font-mono text-[12px] leading-relaxed text-slate-800 outline-none"
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowImportModal(false)}
                className="neu-inset h-[36px] cursor-pointer rounded-full px-4 text-[12px] font-semibold text-slate-500"
              >
                取消
              </button>
              <button
                type="submit"
                disabled={importing}
                className="neu-coral h-[36px] cursor-pointer rounded-full px-5 text-[12px] font-bold text-white disabled:opacity-60"
              >
                {importing ? '导入中...' : '确认导入剧库'}
              </button>
            </div>
          </form>
        </div>
      )}
    </section>
  );
};
