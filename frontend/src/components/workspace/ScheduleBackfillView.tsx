import React, { useEffect, useMemo, useState } from 'react';
import { CheckCircle2, CircleAlert, Copy, ExternalLink, Link2, Pencil, Plus, RotateCcw, X } from 'lucide-react';
import type { BackfillRecord, ManualPublishTask, TikTokAccountInfo } from '../../types';
import { api } from '../../data/apiClient';

const manualGrid = 'grid min-w-[850px] grid-cols-[60px_minmax(0,1.1fr)_minmax(0,1.5fr)_72px_minmax(0,1.3fr)_52px_52px_118px] items-center gap-1.5 px-3';

interface ScheduleBackfillViewProps {
  manualTasks: ManualPublishTask[];
  backfills: BackfillRecord[];
  accounts: TikTokAccountInfo[];
  quotaDone: number;
  quotaTotal: number;
  onPublishingChanged: () => void;
  onToggleVideoStatus: (taskId: number) => void;
}

export const ScheduleBackfillView: React.FC<ScheduleBackfillViewProps> = ({
  manualTasks,
  backfills,
  accounts,
  quotaDone,
  quotaTotal,
  onPublishingChanged,
  onToggleVideoStatus,
}) => {
  const [subTab, setSubTab] = useState<'manual' | 'backfill' | 'accounts'>('manual');
  const [accountFilter, setAccountFilter] = useState<string>('ALL');
  const [dateFilter, setDateFilter] = useState<string>('ALL');
  const [publishFilter, setPublishFilter] = useState<string>('ALL');
  const [videoFilter, setVideoFilter] = useState<string>('ALL');
  const [manualSearch, setManualSearch] = useState<string>('');
  const [editingTask, setEditingTask] = useState<ManualPublishTask | null>(null);
  const [urlInput, setUrlInput] = useState('');
  const [savingTaskId, setSavingTaskId] = useState<number | null>(null);
  const [confirmClear, setConfirmClear] = useState<ManualPublishTask | null>(null);
  const [toast, setToast] = useState<{ text: string; error: boolean } | null>(null);
  const saving = React.useRef(false);
  const [showAddAccount, setShowAddAccount] = useState(false);
  const [newHandle, setNewHandle] = useState('');
  const [newRegion, setNewRegion] = useState('美国');
  const [newNickname, setNewNickname] = useState('');
  const [newLimit, setNewLimit] = useState(2);
  const [savingAcc, setSavingAcc] = useState(false);

  // Server-side paginated state (80 rows/page -> instant, zero lag across 1,100+ rows)
  const PAGE_SIZE = 80;
  const [manualPage, setManualPage] = useState(0);
  const [manualRows, setManualRows] = useState<ManualPublishTask[]>(manualTasks);
  const [manualTotal, setManualTotal] = useState(manualTasks.length);
  const [pendingTotal, setPendingTotal] = useState(() => manualTasks.filter((t) => t.publishStatus === '未提交').length);
  const [serverDates, setServerDates] = useState<string[]>([]);
  const [serverAccounts, setServerAccounts] = useState<string[]>([]);
  const [manualLoading, setManualLoading] = useState(false);

  const [perfPage, setPerfPage] = useState(0);
  const [perfRows, setPerfRows] = useState<BackfillRecord[]>(backfills);
  const [perfTotal, setPerfTotal] = useState(backfills.length);
  const [perfAllTotal, setPerfAllTotal] = useState(backfills.length);
  const [perfDateFilter, setPerfDateFilter] = useState('ALL');
  const [perfAccountFilter, setPerfAccountFilter] = useState('ALL');
  const [perfSearch, setPerfSearch] = useState('');
  const [perfDates, setPerfDates] = useState<string[]>([]);
  const [perfAccounts, setPerfAccounts] = useState<string[]>([]);
  const [perfLoading, setPerfLoading] = useState(false);
  const [reloadTick, setReloadTick] = useState(0);

  const [debouncedManualSearch, setDebouncedManualSearch] = useState('');
  const [debouncedPerfSearch, setDebouncedPerfSearch] = useState('');

  useEffect(() => {
    const t = window.setTimeout(() => {
      setDebouncedManualSearch(manualSearch);
      setManualPage(0);
    }, 220);
    return () => window.clearTimeout(t);
  }, [manualSearch]);

  useEffect(() => {
    const t = window.setTimeout(() => {
      setDebouncedPerfSearch(perfSearch);
      setPerfPage(0);
    }, 220);
    return () => window.clearTimeout(t);
  }, [perfSearch]);

  useEffect(() => {
    let cancelled = false;
    setManualLoading(true);
    api
      .listManualTasks({
        account: accountFilter,
        date: dateFilter,
        publish_status: publishFilter,
        video_status: videoFilter,
        q: debouncedManualSearch,
        limit: PAGE_SIZE,
        offset: manualPage * PAGE_SIZE,
      })
      .then((res) => {
        if (cancelled) return;
        setManualRows(res.tasks || []);
        if (manualPage > 0 && manualPage * PAGE_SIZE >= res.total) {
          setManualPage(Math.max(0, Math.ceil(res.total / PAGE_SIZE) - 1));
        }
        setManualTotal(res.total ?? 0);
        setPendingTotal(res.pending_total ?? 0);
        if (Array.isArray(res.dates)) setServerDates(res.dates);
        if (Array.isArray(res.accounts)) setServerAccounts(res.accounts);
      })
      .catch(() => {
        // fallback to prop rows if offline
      })
      .finally(() => {
        if (!cancelled) setManualLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [accountFilter, dateFilter, publishFilter, videoFilter, debouncedManualSearch, manualPage, reloadTick, manualTasks]);

  useEffect(() => {
    let cancelled = false;
    setPerfLoading(true);
    api
      .listPerformance({
        account: perfAccountFilter,
        date: perfDateFilter,
        q: debouncedPerfSearch,
        limit: PAGE_SIZE,
        offset: perfPage * PAGE_SIZE,
      })
      .then((res) => {
        if (cancelled) return;
        setPerfRows(res.records || []);
        if (perfPage > 0 && perfPage * PAGE_SIZE >= res.total) {
          setPerfPage(Math.max(0, Math.ceil(res.total / PAGE_SIZE) - 1));
        }
        setPerfTotal(res.total ?? 0);
        setPerfAllTotal(res.all_total ?? res.total ?? 0);
        if (Array.isArray(res.dates)) setPerfDates(res.dates);
        if (Array.isArray(res.accounts)) setPerfAccounts(res.accounts);
      })
      .catch(() => {
        // fallback
      })
      .finally(() => {
        if (!cancelled) setPerfLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [perfAccountFilter, perfDateFilter, debouncedPerfSearch, perfPage, reloadTick, backfills]);

  const pendingCount = pendingTotal;

  const uniqueAccounts = useMemo(
    () => (serverAccounts.length > 0 ? serverAccounts : Array.from(new Set(manualTasks.map((t) => t.account).filter(Boolean))).sort()),
    [serverAccounts, manualTasks]
  );

  const uniqueDates = useMemo(
    () => (serverDates.length > 0 ? serverDates : Array.from(new Set(manualTasks.map((t) => t.date).filter(Boolean))).sort().reverse()),
    [serverDates, manualTasks]
  );

  const todayStr = useMemo(() => {
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, '0');
    const d = String(now.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
  }, []);

  const manualTotalPages = Math.max(1, Math.ceil(manualTotal / PAGE_SIZE));
  const perfTotalPages = Math.max(1, Math.ceil(perfTotal / PAGE_SIZE));

  const triggerToast = (text: string, error = false) => setToast({ text, error });

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), toast.error ? 6500 : 3800);
    return () => window.clearTimeout(timer);
  }, [toast]);

  useEffect(() => {
    if (!confirmClear) return;
    const timer = window.setTimeout(() => setConfirmClear(null), 4000);
    return () => window.clearTimeout(timer);
  }, [confirmClear]);

  const refreshPublishing = () => {
    setReloadTick((n) => n + 1);
    onPublishingChanged();
  };

  const applyTaskChange = (task: ManualPublishTask) => {
    setManualRows((prev) => prev.map((row) => row.id === task.id ? task : row));
    refreshPublishing();
  };

  const handleSaveError = (err: unknown) => {
    triggerToast(err instanceof Error ? err.message : '保存失败，请核对任务链接后重试。', true);
    refreshPublishing();
  };

  const openBackfillEditor = (task: ManualPublishTask) => {
    setConfirmClear(null);
    setEditingTask(task);
    setUrlInput(task.tiktokUrl || '');
  };

  const confirmBackfill = async (task: ManualPublishTask) => {
    if (saving.current) return;
    const raw = urlInput.trim();
    const cleanInput = raw.split('?')[0].trim();
    if (!/^https:\/\/(?:www\.|vm\.|vt\.|m\.)?tiktok\.com\/.+/i.test(cleanInput)) {
      triggerToast('请粘贴以 https:// 开头的 TikTok 视频链接', true);
      return;
    }
    if (task.tiktokUrl && cleanInput === task.tiktokUrl) {
      setEditingTask(null);
      setUrlInput('');
      triggerToast('链接未变化');
      return;
    }
    saving.current = true;
    setSavingTaskId(task.id);
    try {
      const res = await api.backfillManualTask(task.id, raw);
      if (res.duplicate) {
        triggerToast('此链接已在数据回填表中，请核对后重新填写。', true);
        return;
      }
      setEditingTask(null);
      setUrlInput('');
      applyTaskChange(res.task ?? {
        ...task,
        publishStatus: '已提交',
        pluginStatus: 'published',
        videoStatus: '正常',
        tiktokUrl: res.cleanUrl,
      });
      triggerToast(res.updated
        ? `已修改 #${task.id} 的发布链接，已同步数据回填表。`
        : `已回填 #${task.id} 的链接${res.stripped ? '，已去除查询参数' : ''}。`
      );
    } catch (err) {
      handleSaveError(err);
    } finally {
      saving.current = false;
      setSavingTaskId(null);
    }
  };

  const handleClearBackfill = async (task: ManualPublishTask) => {
    if (saving.current) return;
    saving.current = true;
    setSavingTaskId(task.id);
    try {
      const res = await api.clearManualTaskBackfill(task.id);
      applyTaskChange(res.task);
      triggerToast(`#${task.id} 已撤回链接并退回未提交。`);
    } catch (err) {
      handleSaveError(err);
    } finally {
      setConfirmClear(null);
      saving.current = false;
      setSavingTaskId(null);
    }
  };

  const handleCreateAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    const h = newHandle.trim().replace(/^@/, '');
    if (!h) return;
    setSavingAcc(true);
    try {
      await api.createAccount({
        handle: h,
        region: newRegion.trim() || '美国',
        nickname: newNickname.trim(),
        daily_limit: Number(newLimit) || 2,
      });
      setShowAddAccount(false);
      setNewHandle('');
      setNewNickname('');
      triggerToast(`已添加 TikTok 账号 @${h}`);
    } catch (err: any) {
      triggerToast(err?.message || '添加账号失败', true);
    } finally {
      setSavingAcc(false);
    }
  };

  return (
    <section className="neu-raised flex h-full min-w-0 flex-1 flex-col gap-3 rounded-[28px] p-4">
      {/* Single Compact Top Toolbar: Sub-Tabs + Filters + Actions */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2.5">
          {/* 3-Tab Sub-Switcher */}
          <div className="neu-inset flex h-[32px] items-center gap-0.5 rounded-full p-0.5 text-[12px] leading-4">
            <button
              type="button"
              onClick={() => setSubTab('manual')}
              className={`cursor-pointer rounded-full px-3 py-1 transition-all ${
                subTab === 'manual' ? 'neu-soft font-bold text-rose-500' : 'font-semibold text-slate-500'
              }`}
            >
              人工任务 ({pendingCount} 待发)
            </button>
            <button
              type="button"
              onClick={() => setSubTab('backfill')}
              className={`cursor-pointer rounded-full px-3 py-1 transition-all ${
                subTab === 'backfill' ? 'neu-soft font-bold text-rose-500' : 'font-semibold text-slate-500'
              }`}
            >
              数据回填 ({perfAllTotal})
            </button>
            <button
              type="button"
              onClick={() => setSubTab('accounts')}
              className={`cursor-pointer rounded-full px-3 py-1 transition-all ${
                subTab === 'accounts' ? 'neu-soft font-bold text-rose-500' : 'font-semibold text-slate-500'
              }`}
            >
              TikTok 账号 ({accounts.length})
            </button>
          </div>

          {/* 4 Full ShortDrama Filters for Manual Tasks */}
          {subTab === 'manual' && (
            <div className="flex flex-wrap items-center gap-1.5">
              <select
                value={accountFilter}
                onChange={(e) => {
                  setAccountFilter(e.target.value);
                  setManualPage(0);
                }}
                className="neu-inset h-[30px] cursor-pointer rounded-full px-2.5 text-[11px] font-semibold text-slate-600 outline-none"
              >
                <option value="ALL">全部账号</option>
                {uniqueAccounts.map((a) => (
                  <option key={a} value={a}>
                    @{a}
                  </option>
                ))}
              </select>

              <select
                value={dateFilter}
                onChange={(e) => {
                  setDateFilter(e.target.value);
                  setManualPage(0);
                }}
                className="neu-inset h-[30px] cursor-pointer rounded-full px-2.5 text-[11px] font-semibold text-slate-600 outline-none"
              >
                <option value="ALL">全部日期 ({uniqueDates.length} 天)</option>
                {uniqueDates.map((d) => (
                  <option key={d} value={d}>
                    {d === todayStr ? `${d}（今天）` : d}
                  </option>
                ))}
              </select>

              {uniqueDates.includes(todayStr) && (
                <button
                  type="button"
                  onClick={() => {
                    setDateFilter(dateFilter === todayStr ? 'ALL' : todayStr);
                    setManualPage(0);
                  }}
                  className={`h-[30px] cursor-pointer rounded-full px-2.5 text-[11px] font-bold transition-all ${
                    dateFilter === todayStr
                      ? 'neu-coral text-white'
                      : 'neu-soft text-slate-600 hover:text-rose-500'
                  }`}
                >
                  今天
                </button>
              )}

              <select
                value={publishFilter}
                onChange={(e) => {
                  setPublishFilter(e.target.value);
                  setManualPage(0);
                }}
                className="neu-inset h-[30px] cursor-pointer rounded-full px-2.5 text-[11px] font-semibold text-slate-600 outline-none"
              >
                <option value="ALL">全部发布状态</option>
                <option value="未提交">未提交</option>
                <option value="已提交">已提交</option>
              </select>

              <select
                value={videoFilter}
                onChange={(e) => {
                  setVideoFilter(e.target.value);
                  setManualPage(0);
                }}
                className="neu-inset h-[30px] cursor-pointer rounded-full px-2.5 text-[11px] font-semibold text-slate-600 outline-none"
              >
                <option value="ALL">全部视频状态</option>
                <option value="正常">正常</option>
                <option value="待检">待检</option>
                <option value="异常">异常</option>
              </select>

              <input
                type="text"
                value={manualSearch}
                onChange={(e) => setManualSearch(e.target.value)}
                placeholder="搜剧名 / 账号..."
                className="neu-inset h-[30px] w-[140px] rounded-full px-3 text-[11px] text-slate-700 placeholder:text-slate-400 outline-none"
              />

              <span className="text-[11px] font-semibold text-slate-400">
                {manualLoading ? '加载中...' : `共 ${manualTotal} 条`}
              </span>
            </div>
          )}

          {/* Filters for Backfill / Performance */}
          {subTab === 'backfill' && (
            <div className="flex flex-wrap items-center gap-1.5">
              <select
                value={perfAccountFilter}
                onChange={(e) => {
                  setPerfAccountFilter(e.target.value);
                  setPerfPage(0);
                }}
                className="neu-inset h-[30px] cursor-pointer rounded-full px-2.5 text-[11px] font-semibold text-slate-600 outline-none"
              >
                <option value="ALL">全部账号</option>
                {perfAccounts.map((a) => (
                  <option key={a} value={a}>
                    @{a}
                  </option>
                ))}
              </select>
              <select
                value={perfDateFilter}
                onChange={(e) => {
                  setPerfDateFilter(e.target.value);
                  setPerfPage(0);
                }}
                className="neu-inset h-[30px] cursor-pointer rounded-full px-2.5 text-[11px] font-semibold text-slate-600 outline-none"
              >
                <option value="ALL">全部日期 ({perfDates.length} 天)</option>
                {perfDates.map((d) => (
                  <option key={d} value={d}>
                    {d === todayStr ? `${d}（今天）` : d}
                  </option>
                ))}
              </select>
              <input
                type="text"
                value={perfSearch}
                onChange={(e) => setPerfSearch(e.target.value)}
                placeholder="搜剧名 / 账号 / 链接..."
                className="neu-inset h-[30px] w-[160px] rounded-full px-3 text-[11px] text-slate-700 placeholder:text-slate-400 outline-none"
              />
              <span className="text-[11px] font-semibold text-slate-400">
                {perfLoading ? '加载中...' : `共 ${perfTotal} 条`}
              </span>
            </div>
          )}
        </div>

        {/* Right Actions / Toast */}
        <div className="flex items-center gap-2">
          {toast && (
            <span role={toast.error ? 'alert' : 'status'} className={`flex items-center gap-1 rounded-xl border px-3 py-1 text-[12px] font-semibold ${
              toast.error ? 'border-rose-200 bg-rose-50 text-rose-700' : 'border-emerald-200 bg-emerald-50 text-emerald-700'
            }`}>
              {toast.error ? <CircleAlert className="h-3 w-3 shrink-0" /> : <CheckCircle2 className="h-3 w-3 shrink-0" />}
              {toast.text}
            </span>
          )}
          {subTab === 'accounts' && (
            <button
              type="button"
              onClick={() => setShowAddAccount(true)}
              className="neu-coral flex h-[30px] cursor-pointer items-center gap-1 rounded-full px-3.5 text-[11px] font-bold text-white"
            >
              <Plus className="h-3.5 w-3.5" />
              添加 TikTok 账号
            </button>
          )}
          <span
            title="今日已发布带链接条数 / 今日排期人工任务总数"
            className="neu-inset rounded-full px-3 py-1 text-[11px] font-bold text-rose-500"
          >
            今日发布 {quotaDone} / {quotaTotal}
          </span>
        </div>
      </div>

      {/* ==================== TAB 1: 人工任务 (Laser-Aligned Compact Single-Line Table) ==================== */}
      {subTab === 'manual' && (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="thin-scroll min-h-0 flex-1 overflow-auto">
            <div className={`${manualGrid} sticky top-0 z-10 border-b border-slate-200 bg-[#f3f6fa] pb-2 text-[11px] font-bold text-slate-500`}>
              <span># / 日期</span>
              <span>账号 / 地区</span>
              <span>剧名标题（插件匹配）</span>
              <span className="text-center">成片 / 封面</span>
              <span>发布链接（回填去参）</span>
              <span className="text-center">是否发布</span>
              <span className="text-center">视频状态</span>
              <span className="text-right">操作</span>
            </div>

            {/* Single-Line Compact 44px Rows */}
            <div className="mt-1.5 flex min-w-[850px] flex-col gap-1.5 pb-2">
              {manualRows.map((t) => {
                const isPublished = t.publishStatus === '已提交';
                const isEditing = editingTask !== null && editingTask.id === t.id;

                return (
                  <div
                    key={t.id}
                    className={`${manualGrid} neu-soft h-[44px] shrink-0 rounded-[12px] text-[12px]`}
                  >
                    {/* # / Date */}
                    <div className="leading-tight">
                      <div className="font-mono text-[11px] font-bold text-slate-500">#{t.id}</div>
                      <div className="text-[10px] text-slate-400">{t.date.slice(5)}</div>
                    </div>

                    {/* Account / Region */}
                    <div className="flex items-center gap-1 min-w-0">
                      <span className="truncate font-semibold text-slate-800">@{t.account}</span>
                      <span className="shrink-0 rounded bg-blue-50 px-1 py-[1px] text-[10px] font-bold text-blue-600">
                        {t.region}
                      </span>
                    </div>

                    {/* Exact Drama Title */}
                    <div className="min-w-0 leading-tight">
                      <div className="truncate font-bold text-slate-800">{t.dramaTitle}</div>
                      <div className="truncate text-[10px] text-slate-400">{t.note}</div>
                    </div>

                    {/* Drive Video & Cover Links (Gap 2: 1-click open/copy for plugin & human check) */}
                    <div className="flex items-center justify-center gap-1 whitespace-nowrap text-[10px] font-bold">
                      {t.driveLink ? (
                        <a
                          href={t.driveLink}
                          target="_blank"
                          rel="noreferrer"
                          className="rounded bg-blue-50 px-1.5 py-0.5 text-blue-600 hover:bg-blue-100"
                          title="打开成片 Drive"
                        >
                          片↗
                        </a>
                      ) : (
                        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-400">片×</span>
                      )}
                      {t.coverLink ? (
                        <a
                          href={t.coverLink}
                          target="_blank"
                          rel="noreferrer"
                          className="rounded bg-emerald-50 px-1.5 py-0.5 text-emerald-700 hover:bg-emerald-100"
                          title="打开封面 Drive"
                        >
                          封↗
                        </a>
                      ) : (
                        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-400">封×</span>
                      )}
                    </div>

                    {/* TikTok URL / Compact Inline Backfill */}
                    <div className="flex items-center gap-1 min-w-0">
                      {isEditing ? (
                        <input
                          autoFocus
                          aria-label={`任务 #${t.id} 的发布链接`}
                          disabled={savingTaskId !== null}
                          type="text"
                          value={urlInput}
                          onChange={(e) => setUrlInput(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' && !e.nativeEvent.isComposing) void confirmBackfill(editingTask);
                            if (e.key === 'Escape') setEditingTask(null);
                          }}
                          placeholder="粘贴链接回车..."
                          className="neu-inset h-[28px] w-full min-w-0 rounded-full px-2 font-mono text-[11px] text-slate-700 outline-none"
                        />
                      ) : t.tiktokUrl ? (
                        <>
                          <Link2 className={`h-3 w-3 shrink-0 ${isPublished ? 'text-emerald-500' : 'text-blue-500'}`} />
                          <a
                            href={t.tiktokUrl}
                            target="_blank"
                            rel="noreferrer"
                            title={t.tiktokUrl}
                            className="truncate font-mono text-[11px] text-slate-600 hover:text-blue-600 hover:underline"
                          >
                            {t.tiktokUrl}
                          </a>
                          <button
                            type="button"
                            onClick={() => {
                              navigator.clipboard?.writeText(t.tiktokUrl);
                              triggerToast('已复制规范化链接');
                            }}
                            className="shrink-0 cursor-pointer text-slate-400 hover:text-slate-700"
                            title="复制链接"
                          >
                            <Copy className="h-3 w-3" />
                          </button>
                        </>
                      ) : isPublished ? (
                        <span className="truncate text-[11px] font-medium text-slate-400">
                          已提交（无链接）
                        </span>
                      ) : (
                        <span className="truncate text-[11px] font-medium text-amber-600">
                          {t.pluginStatus === 'uploaded_pending_check' || String(t.pluginStatus) === 'draft_uploaded'
                            ? '插件已传 · 待发布'
                            : '待插件读取'}
                        </span>
                      )}
                    </div>

                    {/* Publish Status (是否发布) */}
                    <div className="text-center">
                      <span
                        className={`inline-block rounded-full px-2 py-[2px] text-[10px] font-bold ${
                          isPublished
                            ? 'bg-emerald-100 text-emerald-700'
                            : 'bg-amber-100 text-amber-700'
                        }`}
                      >
                        {t.publishStatus}
                      </span>
                    </div>

                    {/* Video Status (视频状态: 正常 / 待检 / 异常 — clickable to toggle) */}
                    <div className="text-center">
                      <button
                        type="button"
                        disabled={savingTaskId !== null}
                        onClick={() => {
                          onToggleVideoStatus(t.id);
                          setManualRows((prev) =>
                            prev.map((row) =>
                              row.id === t.id
                                ? {
                                    ...row,
                                    videoStatus:
                                      row.videoStatus === '正常'
                                        ? '异常'
                                        : row.videoStatus === '异常'
                                          ? '待检'
                                          : '正常',
                                  }
                                : row
                            )
                          );
                        }}
                        title="点击切换视频状态（正常 / 待检 / 异常）"
                        className={`inline-block cursor-pointer rounded-full px-2.5 py-[2px] text-[10px] font-bold transition-transform hover:scale-105 ${
                          t.videoStatus === '正常'
                            ? 'bg-emerald-500 text-white'
                            : t.videoStatus === '异常'
                              ? 'bg-rose-500 text-white'
                              : 'bg-slate-200 text-slate-600'
                        }`}
                      >
                        {t.videoStatus}
                      </button>
                    </div>

                    <fieldset disabled={savingTaskId !== null}
                      className="flex items-center justify-end gap-1 whitespace-nowrap text-[11px] font-bold disabled:opacity-60">
                      {isEditing ? (
                        <>
                          <button type="button" disabled={!urlInput.trim()} onClick={() => void confirmBackfill(editingTask)}
                            className="neu-coral h-6 cursor-pointer rounded-full px-2.5 text-white disabled:opacity-40">
                            {savingTaskId === t.id ? '保存中…' : isPublished || t.tiktokUrl ? '保存' : '确认'}
                          </button>
                          <button type="button" onClick={() => { setEditingTask(null); setUrlInput(''); }}
                            className="neu-soft h-6 cursor-pointer rounded-full px-2 text-slate-600">取消</button>
                        </>
                      ) : confirmClear && confirmClear.id === t.id ? (
                        <>
                          <button type="button" onClick={() => void handleClearBackfill(confirmClear)}
                            className="h-6 cursor-pointer rounded-full bg-rose-500 px-2.5 text-white">
                            {savingTaskId === t.id ? '撤回中…' : '确认撤回'}
                          </button>
                          <button type="button" onClick={() => setConfirmClear(null)}
                            className="neu-soft h-6 cursor-pointer rounded-full px-2 text-slate-600">取消</button>
                        </>
                      ) : isPublished || t.tiktokUrl ? (
                        <>
                          <button type="button" onClick={() => openBackfillEditor(t)} title="修改此任务的发布链接"
                            className="flex h-6 cursor-pointer items-center gap-1 rounded-full bg-blue-100 px-2.5 text-blue-700 hover:bg-blue-200">
                            <Pencil className="h-3 w-3" /> 修改
                          </button>
                          <button type="button" onClick={() => { setEditingTask(null); setConfirmClear(t); }}
                            title="撤回链接，任务退回未提交" className="flex h-6 cursor-pointer items-center gap-0.5 rounded-full px-1.5 text-slate-500 hover:bg-rose-50 hover:text-rose-600">
                            <RotateCcw className="h-3 w-3" /> 撤回
                          </button>
                        </>
                      ) : (
                        <button type="button" onClick={() => openBackfillEditor(t)}
                          className="neu-coral h-6 cursor-pointer rounded-full px-3 text-white">回填链接</button>
                      )}
                    </fieldset>
                  </div>
                );
              })}
            </div>
          </div>
          {manualTotalPages > 1 && (
            <div className="flex items-center justify-center gap-2.5 py-2.5 text-[11.5px]">
              <button
                type="button"
                disabled={manualPage === 0}
                onClick={() => setManualPage((p) => Math.max(0, p - 1))}
                className="neu-soft cursor-pointer rounded-full px-3.5 py-1 font-bold text-slate-700 hover:text-rose-500 disabled:cursor-not-allowed disabled:opacity-40"
              >
                上一页
              </button>
              <span className="font-mono font-semibold text-slate-500">
                第 {manualPage + 1} / {manualTotalPages} 页（共 {manualTotal} 条）
              </span>
              <button
                type="button"
                disabled={manualPage + 1 >= manualTotalPages}
                onClick={() => setManualPage((p) => Math.min(manualTotalPages - 1, p + 1))}
                className="neu-soft cursor-pointer rounded-full px-3.5 py-1 font-bold text-slate-700 hover:text-rose-500 disabled:cursor-not-allowed disabled:opacity-40"
              >
                下一页
              </button>
            </div>
          )}
        </div>
      )}

      {/* ==================== TAB 2: 数据回填 (performance) ==================== */}
      {subTab === 'backfill' && (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="grid grid-cols-12 items-center gap-2 border-b border-slate-200/80 px-3 pb-2 text-[11px] font-bold text-slate-400">
            <span className="col-span-3">剧名</span>
            <span className="col-span-2">账号 / 发布日</span>
            <span className="col-span-3">规范化视频链接（已去 ?）</span>
            <span className="col-span-1 text-center">已回填</span>
            <span className="col-span-2">播放量（plays）</span>
            <span className="col-span-1 text-right">下载/收入</span>
          </div>

          <div className="thin-scroll mt-1.5 flex flex-1 flex-col gap-1.5 overflow-y-auto pr-0.5">
            {perfRows.map((b) => {
              const pct = Math.min(100, Math.round((b.views / 5000) * 100));
              return (
                <div
                  key={b.id}
                  className="neu-soft grid h-[44px] shrink-0 grid-cols-12 items-center gap-2 rounded-[12px] px-3 text-[12px]"
                >
                  <div className="col-span-3 truncate font-bold text-slate-800">{b.drama}</div>
                  <div className="col-span-2 leading-tight">
                    <div className="font-semibold text-slate-700">@{b.account}</div>
                    <div className="text-[10px] text-slate-400">{b.publishDate}</div>
                  </div>
                  <div className="col-span-3 flex items-center gap-1.5 min-w-0">
                    <span className="truncate font-mono text-[11px] text-slate-500">
                      {b.cleanUrl}
                    </span>
                    <a
                      href={b.cleanUrl}
                      target="_blank"
                      rel="noreferrer"
                      className="neu-inset flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-slate-500 hover:text-blue-600"
                    >
                      <ExternalLink className="h-2.5 w-2.5" />
                    </a>
                  </div>
                  <div className="col-span-1 text-center">
                    <span
                      className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                        b.backfilled === '是' ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-200 text-slate-500'
                      }`}
                    >
                      {b.backfilled}
                    </span>
                  </div>
                  <div className="col-span-2 flex items-center gap-2">
                    <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-200">
                      <div
                        className={`h-full rounded-full ${
                          b.views >= 3000
                            ? 'bg-emerald-500'
                            : b.views >= 1000
                              ? 'bg-blue-500'
                              : 'bg-amber-400'
                        }`}
                        style={{ width: `${Math.max(8, pct)}%` }}
                      />
                    </div>
                    <span className="w-11 text-right font-mono text-[11px] font-bold text-slate-700">
                      {b.views}
                    </span>
                  </div>
                  <div className="col-span-1 text-right font-mono text-[11px] font-bold text-slate-800">
                    {b.downloads} / ${b.revenue}
                  </div>
                </div>
              );
            })}
            {perfTotalPages > 1 && (
              <div className="flex items-center justify-center gap-2.5 py-2.5 text-[11.5px]">
                <button
                  type="button"
                  disabled={perfPage === 0}
                  onClick={() => setPerfPage((p) => Math.max(0, p - 1))}
                  className="neu-soft cursor-pointer rounded-full px-3.5 py-1 font-bold text-slate-700 hover:text-rose-500 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  上一页
                </button>
                <span className="font-mono font-semibold text-slate-500">
                  第 {perfPage + 1} / {perfTotalPages} 页（共 {perfTotal} 条）
                </span>
                <button
                  type="button"
                  disabled={perfPage + 1 >= perfTotalPages}
                  onClick={() => setPerfPage((p) => Math.min(perfTotalPages - 1, p + 1))}
                  className="neu-soft cursor-pointer rounded-full px-3.5 py-1 font-bold text-slate-700 hover:text-rose-500 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  下一页
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {/* ==================== TAB 3: TikTok 账号池 ==================== */}
      {subTab === 'accounts' && (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="grid grid-cols-12 items-center gap-2 border-b border-slate-200/80 px-3 pb-2 text-[11px] font-bold text-slate-400">
            <span className="col-span-2">账号 / 状态</span>
            <span className="col-span-1 text-center">地区/今日</span>
            <span className="col-span-6">已发剧目（自动同步 · 防同号复发）</span>
            <span className="col-span-3 text-right">备注 / 门禁</span>
          </div>

          <div className="thin-scroll mt-1.5 flex flex-1 flex-col gap-1.5 overflow-y-auto pr-0.5">
            {accounts.map((acc) => (
              <div
                key={acc.handle}
                className={`neu-soft grid h-[46px] shrink-0 grid-cols-12 items-center gap-2 rounded-[12px] px-3 text-[12px] ${
                  acc.status === '停用' ? 'opacity-60' : ''
                }`}
              >
                <div className="col-span-2 flex items-center gap-1.5 min-w-0">
                  <span className="truncate font-bold text-slate-900">@{acc.handle}</span>
                  <span
                    className={`shrink-0 rounded-full px-1.5 py-[1px] text-[10px] font-bold ${
                      acc.status === '活跃'
                        ? 'bg-emerald-100 text-emerald-700'
                        : acc.status === '僵尸待核'
                          ? 'bg-amber-100 text-amber-700'
                          : 'bg-slate-200 text-slate-500'
                    }`}
                  >
                    {acc.status}
                  </span>
                </div>
                <div className="col-span-1 text-center text-[11px] font-semibold text-slate-600">
                  {acc.region} · {acc.todayCount}/2
                </div>
                <div className="col-span-6 flex items-center gap-1.5 overflow-hidden">
                  {acc.publishedDramas.length > 0 ? (
                    acc.publishedDramas.map((d) => (
                      <span
                        key={d.drama}
                        className="shrink-0 rounded-full bg-blue-50 px-2 py-0.5 text-[10px] font-semibold text-blue-700"
                      >
                        {d.drama} · 已发 {d.count}
                      </span>
                    ))
                  ) : (
                    <span className="text-[11px] text-slate-400">关停业务线隔离</span>
                  )}
                </div>
                <div className="col-span-3 truncate text-right text-[11px] text-slate-500">
                  {acc.note}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
      {showAddAccount && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/20 p-6 backdrop-blur-[2px]">
          <form
            onSubmit={handleCreateAccount}
            className="neu-raised flex w-full max-w-[440px] flex-col gap-3.5 rounded-[28px] p-6"
          >
            <div className="flex items-center justify-between">
              <span className="text-[15px] font-extrabold text-slate-900">添加 TikTok 发布账号</span>
              <button
                type="button"
                onClick={() => setShowAddAccount(false)}
                className="neu-soft flex h-7 w-7 cursor-pointer items-center justify-center rounded-full text-slate-500"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
            <label className="flex flex-col gap-1 text-[12px] font-bold text-slate-600">
              账号 Handle（不带 @）
              <input
                type="text"
                required
                value={newHandle}
                onChange={(e) => setNewHandle(e.target.value)}
                placeholder="例如：drama_us_01"
                className="neu-inset h-[38px] rounded-xl px-3 text-[12px] font-semibold text-slate-800 outline-none"
              />
            </label>
            <div className="grid grid-cols-2 gap-3">
              <label className="flex flex-col gap-1 text-[12px] font-bold text-slate-600">
                市场 / 地区
                <input
                  type="text"
                  value={newRegion}
                  onChange={(e) => setNewRegion(e.target.value)}
                  className="neu-inset h-[38px] rounded-xl px-3 text-[12px] font-semibold text-slate-800 outline-none"
                />
              </label>
              <label className="flex flex-col gap-1 text-[12px] font-bold text-slate-600">
                每日发布上限
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={newLimit}
                  onChange={(e) => setNewLimit(Number(e.target.value))}
                  className="neu-inset h-[38px] rounded-xl px-3 text-[12px] font-semibold text-slate-800 outline-none"
                />
              </label>
            </div>
            <label className="flex flex-col gap-1 text-[12px] font-bold text-slate-600">
              备注 / 昵称（可选）
              <input
                type="text"
                value={newNickname}
                onChange={(e) => setNewNickname(e.target.value)}
                placeholder="例如：美区主力号"
                className="neu-inset h-[38px] rounded-xl px-3 text-[12px] font-semibold text-slate-800 outline-none"
              />
            </label>
            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setShowAddAccount(false)}
                className="neu-inset h-[36px] cursor-pointer rounded-full px-4 text-[12px] font-semibold text-slate-500"
              >
                取消
              </button>
              <button
                type="submit"
                disabled={savingAcc}
                className="neu-coral h-[36px] cursor-pointer rounded-full px-5 text-[12px] font-bold text-white disabled:opacity-60"
              >
                {savingAcc ? '保存中...' : '确认添加'}
              </button>
            </div>
          </form>
        </div>
      )}
    </section>
  );
};
