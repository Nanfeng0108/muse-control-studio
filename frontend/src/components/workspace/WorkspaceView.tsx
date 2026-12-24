import React, { useMemo, useState } from 'react';
import type {
  AgentMessage,
  BackfillRecord,
  CollectionQuota,
  ManualPublishTask,
  MuseAgent,
  QueueTask,
  ReviewTile,
  TaskStage,
  TikTokAccountInfo,
} from '../../types';
import { CommsStreamView } from './CommsStreamView';
import { ScheduleBackfillView } from './ScheduleBackfillView';
import { NodesAndManualView } from './NodesAndManualView';
import { AssetsInventoryView } from './AssetsInventoryView';
import type { LiveSnapshotSummary } from '../../data/liveAdapter';

export type WorkspaceDomain = 'queue' | 'comms' | 'assets' | 'schedule' | 'nodes';

interface WorkspaceViewProps {
  agents: MuseAgent[];
  adminName?: string;
  tasks: QueueTask[];
  reviewTiles?: ReviewTile[];
  messages: AgentMessage[];
  quotas: CollectionQuota[];
  manualTasks: ManualPublishTask[];
  backfills: BackfillRecord[];
  tiktokAccounts: TikTokAccountInfo[];
  liveSnap?: LiveSnapshotSummary | null;
  quotaDone: number;
  quotaTotal: number;
  initialDomain?: WorkspaceDomain;
  initialCommsAgent?: string | null;
  onDomainChange?: (domain: WorkspaceDomain) => void;
  onCommsAgentChange?: (agentId: string | null) => void;
  onPassReview: (taskId: string) => void;
  onPassTile?: (tileId: string) => void;
  onReworkTile?: (tileId: string) => void;
  onVoidTask: (taskId: string) => void;
  onMarkAuthorized: (agentId: string) => void;
  onSendBroadcast: (targetId: string, content: string, replyToId?: number) => void;
  onPublishingChanged: () => void;
  onToggleVideoStatus: (taskId: number) => void;
  onOnboardAgent: (newAgent: MuseAgent, tokenPreview: string) => void;
  onToggleAgentDisabled: (agentId: string) => void;
  onDeleteAgent?: (agentId: string) => Promise<void>;
  onRotateAgentToken: (agentId: string) => Promise<string>;
  onChangeAgentRole: (agentId: string, newRole: 'edit' | 'supply' | 'review') => Promise<void> | void;
  onPromoteMaster?: (
    agentId: string,
    payload: {
      demote_old_master_to: 'edit' | 'supply' | 'review';
      in_flight_action: 'requeue' | 'abort';
      force_offline: boolean;
    }
  ) => Promise<any>;
}

export const WorkspaceView: React.FC<WorkspaceViewProps> = ({
  agents,
  adminName = 'Admin',
  tasks,
  reviewTiles = [],
  messages,
  quotas,
  manualTasks,
  backfills,
  tiktokAccounts,
  liveSnap,
  quotaDone,
  quotaTotal,
  initialDomain = 'queue',
  initialCommsAgent = null,
  onDomainChange,
  onCommsAgentChange,
  onPassReview,
  onPassTile,
  onReworkTile,
  onVoidTask,
  onMarkAuthorized,
  onSendBroadcast,
  onPublishingChanged,
  onToggleVideoStatus,
  onOnboardAgent,
  onToggleAgentDisabled,
  onDeleteAgent,
  onRotateAgentToken,
  onChangeAgentRole,
  onPromoteMaster,
}) => {
  const [domain, setDomain] = useState<WorkspaceDomain>(initialDomain);
  const [roleFilter, setRoleFilter] = useState<'all' | 'edit' | 'supply' | 'review'>('all');
  const [search, setSearch] = useState('');
  const [expandedTaskId, setExpandedTaskId] = useState<string | null>(null);
  const [issuesDrawerOpen, setIssuesDrawerOpen] = useState(false);

  const workerAgents = useMemo(() => {
    return agents
      .filter((a) => a.column !== 'master')
      .filter((a) => {
        if (roleFilter === 'all') return true;
        if (roleFilter === 'review') return a.column === 'review';
        if (roleFilter === 'supply') return a.roleLabel === '供料';
        return a.column !== 'review' && a.roleLabel !== '供料';
      })
      .filter((a) => {
        if (!search.trim()) return true;
        const q = search.toLowerCase();
        if (a.id.includes(q) || a.roleLabel.toLowerCase().includes(q) || a.name.toLowerCase().includes(q)) return true;
        return tasks.some(
          (t) =>
            t.assignedMuseId === a.id &&
            (t.drama.toLowerCase().includes(q) || t.id.toLowerCase().includes(q) || t.slug.toLowerCase().includes(q))
        );
      });
  }, [agents, roleFilter, search, tasks]);

  const overQuotaCount = quotas.filter((q) => q.pct >= 100).length;
  const blockedCount = tasks.filter(
    (t) => t.status === 'blocked_exclusive' || t.status === 'auth_blocked'
  ).length;
  const openIssuesCount = (liveSnap?.issues || []).filter((i) => i.status !== '已解决').length;

  const activeTasksForAgent = (agentId: string) => {
    const mine = tasks.filter((t) => t.assignedMuseId === agentId && t.status !== 'voided');
    const current =
      mine.find((t) => t.status === 'running' || t.status === 'uploading' || t.status === 'pending_review') ||
      mine.find((t) => t.status === 'auth_blocked' || t.status === 'blocked_exclusive') ||
      null;
    const queued = mine.filter(
      (t) => t.id !== current?.id && (t.status === 'queued' || t.status === 'running' || t.status === 'pending_review')
    );
    const doneCount = mine.filter((t) => t.status === 'done').length;
    return { current, queued, doneCount };
  };

  return (
    <div className="flex h-[calc(100%-80px)] w-full gap-5 px-8 pb-6 pt-2">
      {/* 1) SLIM FLOATING LEFT RAIL (168px) */}
      <aside className="neu-raised flex h-full w-[168px] shrink-0 flex-col justify-between rounded-[26px] px-3.5 py-4 select-none">
        <div className="flex flex-col gap-2">
          <nav className="flex flex-col gap-1.5">
            {[
              { k: 'queue' as const, label: '产线与队列', badge: String(tasks.length), warn: false },
              { k: 'comms' as const, label: '交流区', badge: String(messages.length), warn: false, accent: true },
              {
                k: 'assets' as const,
                label: '剧库与合集',
                badge: overQuotaCount > 0 ? `${overQuotaCount}!` : String(liveSnap?.counts.dramas ?? quotas.length),
                warn: overQuotaCount > 0,
              },
              { k: 'schedule' as const, label: '排班与回填', badge: String(quotaDone), warn: false },
              { k: 'nodes' as const, label: 'Agent 配置', badge: String(agents.length), warn: false },
            ].map((item) => {
              const active = domain === item.k;
              return (
                <button
                  key={item.k}
                  type="button"
                  onClick={() => {
                    setDomain(item.k);
                    onDomainChange?.(item.k);
                  }}
                  className={`flex h-[40px] w-full cursor-pointer items-center justify-between rounded-[14px] px-3 text-[12px] transition-all ${
                    active
                      ? 'neu-inset font-bold text-rose-500'
                      : 'font-semibold text-slate-600 hover:bg-white/50 hover:text-slate-900'
                  }`}
                >
                  <span>{item.label}</span>
                  <span
                    className={`rounded-full px-1.5 py-[1px] text-[10px] font-bold ${
                      item.warn
                        ? 'bg-rose-100 text-rose-600'
                        : item.accent
                          ? 'bg-blue-100 text-blue-600'
                          : active
                            ? 'bg-white text-slate-700'
                            : 'bg-slate-200 text-slate-600'
                    }`}
                  >
                    {item.badge}
                  </span>
                </button>
              );
            })}
          </nav>
        </div>

        {/* Bottom Rail Status: Hetzner + Daily Quota */}
        <div className="flex flex-col gap-2">
          <div className="neu-inset flex flex-col gap-1.5 rounded-2xl p-3">
            <div className="flex items-center gap-1.5 text-[11px] font-bold text-slate-700">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
              Hetzner 渲染机
            </div>
            <div className="text-[11px] font-semibold text-slate-500">
              {liveSnap?.hetzner
                ? `CPU ${liveSnap.hetzner.cpuPct}% · ${liveSnap.hetzner.ffmpegCount} ffmpeg`
                : '负载 68% · 4 ffmpeg'}
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-300/70">
              <div
                className="h-full rounded-full bg-emerald-500"
                style={{ width: `${Math.max(4, liveSnap?.hetzner?.cpuPct ?? 68)}%` }}
              />
            </div>
          </div>

          <div className="neu-inset flex flex-col gap-0.5 rounded-2xl px-3 py-2.5">
            <span className="text-[10px] font-semibold text-slate-500">今日发布 / 排期</span>
            <span className="text-[12px] font-extrabold text-rose-500">
              {quotaDone} / {quotaTotal} · {quotaTotal > 0 ? `${Math.round((quotaDone / quotaTotal) * 100)}%` : '0%'}
            </span>
          </div>
        </div>
      </aside>

      {/* 2) DOMAIN CONTENT: Full-Width Muse Worker Swimlane View (工位泳道) */}
      {domain === 'queue' && (
        <section className="neu-raised relative flex h-full min-w-0 flex-1 flex-col gap-3.5 rounded-[28px] p-5">
          {/* Clean Top Filter Bar */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <h2 className="text-[16px] font-extrabold text-slate-900">生产工单 · 工位视图</h2>
              <div className="neu-inset flex h-[32px] items-center gap-0.5 rounded-full p-0.5 text-[12px]">
                {[
                  { k: 'all' as const, l: `全部工位 (${agents.filter((a) => a.column !== 'master').length})` },
                  { k: 'edit' as const, l: '剪辑' },
                  { k: 'supply' as const, l: '供料' },
                  { k: 'review' as const, l: '审核' },
                ].map((f) => (
                  <button
                    key={f.k}
                    type="button"
                    onClick={() => setRoleFilter(f.k)}
                    className={`cursor-pointer rounded-full px-3 py-1 transition-all ${
                      roleFilter === f.k ? 'neu-soft font-bold text-rose-500' : 'font-semibold text-slate-500 hover:text-slate-700'
                    }`}
                  >
                    {f.l}
                  </button>
                ))}
              </div>
            </div>

            <div className="flex items-center gap-2.5">
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="搜索剧名 / 工单 / 节点..."
                className="neu-inset h-[32px] w-[220px] rounded-full px-3.5 text-[12px] text-slate-700 placeholder:text-slate-400 outline-none"
              />
              <button
                type="button"
                onClick={() => setIssuesDrawerOpen((v) => !v)}
                className={`flex h-[32px] cursor-pointer items-center gap-1.5 rounded-full px-3.5 text-[12px] font-bold transition-all ${
                  issuesDrawerOpen ? 'neu-coral text-white' : 'neu-soft text-slate-700 hover:text-rose-500'
                }`}
              >
                问题工单
                <span
                  className={`rounded-full px-1.5 py-[1px] text-[10px] font-extrabold ${
                    issuesDrawerOpen ? 'bg-white/25 text-white' : 'bg-rose-100 text-rose-500'
                  }`}
                >
                  {openIssuesCount || liveSnap?.issues?.length || 0}
                </span>
              </button>
            </div>
          </div>

          {/* Swimlane Rows */}
          {workerAgents.length === 0 ? (
            <div className="neu-inset flex flex-1 flex-col items-center justify-center rounded-2xl text-center">
              <div className="text-[13px] font-bold text-slate-700">暂无匹配的生产工位</div>
              <p className="mt-1 text-[12px] text-slate-400">
                可在左侧「Agent 配置」中接入新的 Muse 节点
              </p>
            </div>
          ) : (
            <div className="thin-scroll flex flex-1 flex-col gap-3 overflow-y-auto pr-1">
              {workerAgents.map((a) => {
                const isReviewer = a.column === 'review';
                const { current, queued, doneCount } = activeTasksForAgent(a.id);
                const reviewerTiles = isReviewer
                  ? reviewTiles.filter((t) => t.reviewerId === a.id)
                  : [];
                const producerTiles = !isReviewer
                  ? reviewTiles.filter((t) => t.producerId === a.id)
                  : [];

                // Reviewer primary tile (rework > final > draft)
                const sortedReviewerTiles = [...reviewerTiles].sort((x, y) => {
                  const score = (t: ReviewTile) =>
                    t.status === 'rework' ? 0 : t.reviewStage === 'final' ? 1 : 2;
                  return score(x) - score(y);
                });
                const primaryReviewTile = sortedReviewerTiles[0] || null;
                const extraReviewTiles = sortedReviewerTiles.slice(1);
                const primaryProducerTile = producerTiles[0] || null;

                const isWorking = !a.disabled && (
                  isReviewer
                    ? reviewerTiles.length > 0 || a.state === 'working'
                    : a.state === 'working'
                );
                const isAwaitingReview =
                  !a.disabled &&
                  !isReviewer &&
                  !isWorking &&
                  (current?.status === 'pending_review' || producerTiles.length > 0);
                const isBlocked = a.state === 'auth_blocked' || current?.status === 'blocked_exclusive';
                const statusLabelText = a.disabled
                  ? '已停用'
                  : isBlocked
                    ? '等待授权'
                    : isWorking
                      ? isReviewer
                        ? `审片中 (${reviewerTiles.length})`
                        : '运行中'
                      : isAwaitingReview
                        ? '等审中'
                        : '待机空闲';

                return (
                  <div
                    key={a.id}
                    className={`neu-soft flex items-center gap-4 rounded-[22px] px-4 py-3.5 transition-all ${
                      a.disabled ? 'opacity-55' : ''
                    }`}
                  >
                    {/* Left: Muse Node Identity */}
                    <div className="flex w-[168px] shrink-0 items-center gap-3">
                      <div
                        className="relative flex h-11 w-11 shrink-0 items-center justify-center rounded-full p-[2px]"
                        style={{
                          background: `conic-gradient(${a.accentColor} ${isWorking ? Math.max(a.progress, 25) : isAwaitingReview ? 100 : 100}%, #E2E8F0 0%)`,
                        }}
                      >
                        <img
                          src={isWorking || isAwaitingReview ? '/avatars/muse-working.png' : '/avatars/muse-idle.png'}
                          alt={a.name}
                          className="h-full w-full rounded-full border-2 border-white object-cover"
                        />
                        <span
                          className={`absolute -bottom-0.5 -right-0.5 h-3 w-3 rounded-full border-2 border-white ${
                            a.disabled
                              ? 'bg-slate-400'
                              : isBlocked
                                ? 'bg-amber-400'
                                : isWorking
                                  ? 'bg-emerald-500'
                                  : isAwaitingReview
                                    ? 'bg-violet-500'
                                    : 'bg-slate-300'
                          }`}
                        />
                      </div>
                      <div className="min-w-0 leading-tight">
                        <div className="truncate text-[13px] font-extrabold text-slate-900">
                          {a.id}号 · {a.roleLabel}
                        </div>
                        <div className="mt-0.5 flex items-center gap-1.5 text-[11px] text-slate-400">
                          <span
                            className={
                              isAwaitingReview
                                ? 'font-semibold text-violet-600'
                                : isWorking
                                  ? 'font-semibold text-emerald-600'
                                  : ''
                            }
                          >
                            {statusLabelText}
                          </span>
                          {doneCount > 0 && !isReviewer && (
                            <span className="rounded-full bg-emerald-50 px-1.5 py-[1px] text-[10px] font-bold text-emerald-600">
                              已完成 {doneCount}
                            </span>
                          )}
                        </div>
                      </div>
                    </div>

                    {/* Middle: Current Active Production / Review Card */}
                    <div className="min-w-0 flex-1">
                      {isReviewer ? (
                        primaryReviewTile ? (
                          <div className="group neu-inset flex items-center justify-between gap-3 rounded-2xl px-4 py-2.5">
                            <div className="min-w-0 flex-1">
                              <div className="flex items-center gap-2">
                                <span className="font-mono text-[11px] font-bold text-slate-400">
                                  {primaryReviewTile.producerId}号来稿
                                </span>
                                <span className="truncate text-[12px] font-bold text-slate-900">
                                  {primaryReviewTile.drama} {primaryReviewTile.ep}
                                </span>
                                <span
                                  className={`shrink-0 rounded-full px-2 py-[1px] text-[10px] font-bold ${
                                    primaryReviewTile.status === 'rework'
                                      ? 'bg-rose-100 text-rose-600'
                                      : primaryReviewTile.reviewStage === 'draft'
                                        ? 'bg-sky-100 text-sky-700'
                                        : 'bg-violet-100 text-violet-700'
                                  }`}
                                >
                                  {primaryReviewTile.status === 'rework'
                                    ? '返工复审中'
                                    : primaryReviewTile.reviewStage === 'draft'
                                      ? '底稿初审中'
                                      : '成片终审中'}
                                </span>
                              </div>
                              <div className="mt-1.5 flex items-center gap-2.5">
                                <div className="h-1.5 max-w-[220px] flex-1 overflow-hidden rounded-full bg-slate-200/80">
                                  <div
                                    className="h-full rounded-full transition-all"
                                    style={{
                                      width: primaryReviewTile.status === 'rework' ? '35%' : '62%',
                                      backgroundColor:
                                        primaryReviewTile.status === 'rework'
                                          ? '#EF4444'
                                          : primaryReviewTile.reviewStage === 'draft'
                                            ? '#0EA5E9'
                                            : '#8B5CF6',
                                    }}
                                  />
                                </div>
                                <span className="text-[11px] font-semibold text-slate-400">
                                  {primaryReviewTile.reviewStage === 'draft' ? '初审把关' : '1080 成片细查'} · 共 {reviewerTiles.length} 件在审
                                </span>
                              </div>
                            </div>
                            <div className="flex shrink-0 items-center gap-1.5">
                              {onPassTile && (
                                <button
                                  type="button"
                                  onClick={() => onPassTile(primaryReviewTile.id)}
                                  className="cursor-pointer rounded-full bg-emerald-500 px-3 py-1 text-[11px] font-bold text-white hover:bg-emerald-600"
                                >
                                  通过
                                </button>
                              )}
                              {onReworkTile && (
                                <button
                                  type="button"
                                  onClick={() => onReworkTile(primaryReviewTile.id)}
                                  className="cursor-pointer rounded-full bg-rose-500 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-rose-600"
                                >
                                  返工
                                </button>
                              )}
                            </div>
                          </div>
                        ) : (
                          <div className="neu-inset flex h-[54px] items-center justify-between rounded-2xl px-4 text-[12px] text-slate-400">
                            <span>当前待审池无指派审件 · 等待新底稿或成片送审</span>
                            <span className="text-[11px]">心跳 {a.health.pollOk ? `${a.health.pollAgeSec}s 前` : '未上报'}</span>
                          </div>
                        )
                      ) : current ? (
                        <div className="group neu-inset flex items-center justify-between gap-3 rounded-2xl px-4 py-2.5">
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-2">
                              <span className="font-mono text-[11px] font-bold text-slate-400">{current.id}</span>
                              <span className="truncate text-[12px] font-bold text-slate-900">{current.drama}</span>
                              <span
                                className={`shrink-0 rounded-full px-2 py-[1px] text-[10px] font-bold ${
                                  current.status === 'pending_review'
                                    ? 'bg-violet-100 text-violet-700'
                                    : current.status === 'blocked_exclusive' || current.status === 'auth_blocked'
                                      ? 'bg-amber-100 text-amber-700'
                                      : 'bg-blue-100 text-blue-700'
                                }`}
                              >
                                {current.statusLabel}
                              </span>
                            </div>
                            <div className="mt-1.5 flex items-center gap-2.5">
                              <div className="h-1.5 max-w-[220px] flex-1 overflow-hidden rounded-full bg-slate-200/80">
                                <div
                                  className="h-full rounded-full transition-all"
                                  style={{
                                    width: `${Math.max(8, current.progress || a.progress || 15)}%`,
                                    backgroundColor: a.accentColor,
                                  }}
                                />
                              </div>
                              <span className="text-[11px] font-semibold text-slate-400">
                                {current.stageLabel} · {current.updatedAt}
                              </span>
                            </div>
                          </div>

                          {/* Subtle Action Controls (no loud red clutter) */}
                          <div className="flex shrink-0 items-center gap-1.5">
                            {current.status === 'pending_review' && (
                              <button
                                type="button"
                                onClick={() => onPassReview(current.id)}
                                className="cursor-pointer rounded-full bg-emerald-500 px-3 py-1 text-[11px] font-bold text-white hover:bg-emerald-600"
                              >
                                过检交付
                              </button>
                            )}
                            {current.status === 'auth_blocked' && (
                              <button
                                type="button"
                                onClick={() => onMarkAuthorized(a.id)}
                                className="cursor-pointer rounded-full bg-blue-500 px-3 py-1 text-[11px] font-bold text-white hover:bg-blue-600"
                              >
                                确认授权
                              </button>
                            )}
                            <button
                              type="button"
                              title="取消该工单（仅在剧目取消或任务卡死时使用）"
                              onClick={() => {
                                if (window.confirm(`确定要取消工单 ${current.id}（${current.drama}）吗？取消后旧回执将被系统拦截。`)) {
                                  onVoidTask(current.id);
                                }
                              }}
                              className="cursor-pointer rounded-full px-2.5 py-1 text-[11px] font-semibold text-slate-400 opacity-0 transition-all hover:bg-rose-50 hover:text-rose-500 group-hover:opacity-100"
                            >
                              取消
                            </button>
                          </div>
                        </div>
                      ) : primaryProducerTile ? (
                        <div className="neu-inset flex items-center justify-between gap-3 rounded-2xl px-4 py-2.5">
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-2">
                              <span className="truncate text-[12px] font-bold text-slate-900">
                                {primaryProducerTile.drama} {primaryProducerTile.ep}
                              </span>
                              <span
                                className={`shrink-0 rounded-full px-2 py-[1px] text-[10px] font-bold ${
                                  primaryProducerTile.status === 'rework'
                                    ? 'bg-rose-100 text-rose-600'
                                    : primaryProducerTile.reviewStage === 'draft'
                                      ? 'bg-sky-100 text-sky-700'
                                      : 'bg-violet-100 text-violet-700'
                                }`}
                              >
                                {primaryProducerTile.status === 'rework'
                                  ? '待返工'
                                  : primaryProducerTile.reviewStage === 'draft'
                                    ? `等待 ${primaryProducerTile.reviewerId || '审核'}号初审`
                                    : `等待 ${primaryProducerTile.reviewerId || '审核'}号终审`}
                              </span>
                            </div>
                            <div className="mt-1.5 flex items-center gap-2.5">
                              <div className="h-1.5 max-w-[220px] flex-1 overflow-hidden rounded-full bg-slate-200/80">
                                <div
                                  className="h-full rounded-full"
                                  style={{
                                    width: primaryProducerTile.reviewStage === 'draft' ? '35%' : '100%',
                                    backgroundColor:
                                      primaryProducerTile.reviewStage === 'draft' ? '#0EA5E9' : '#8B5CF6',
                                  }}
                                />
                              </div>
                              <span className="text-[11px] font-semibold text-slate-400">
                                后续批次在审 · 过审后继续渲染交付
                              </span>
                            </div>
                          </div>
                        </div>
                      ) : (
                        <div className="neu-inset flex h-[54px] items-center justify-between rounded-2xl px-4 text-[12px] text-slate-400">
                          <span>当前工位空闲 · 等待 01 主脑下发新工单</span>
                          <span className="text-[11px]">心跳 {a.health.pollOk ? `${a.health.pollAgeSec}s 前` : '未上报'}</span>
                        </div>
                      )}
                    </div>

                    {/* Right: Upcoming Queued Tasks / Extra Review Queue Chips */}
                    <div className="flex w-[290px] shrink-0 flex-col gap-1.5">
                      {isReviewer ? (
                        <>
                          <div className="flex items-center justify-between text-[11px] font-bold text-slate-400">
                            <span>其余在审</span>
                            <span>{extraReviewTiles.length > 0 ? `+${extraReviewTiles.length} 件待审` : '暂无积压'}</span>
                          </div>
                          <div className="flex flex-wrap gap-1.5">
                            {extraReviewTiles.length === 0 ? (
                              <span className="rounded-full bg-slate-100/80 px-2.5 py-1 text-[11px] text-slate-400">
                                暂无其余审件
                              </span>
                            ) : (
                              extraReviewTiles.slice(0, 3).map((rt) => (
                                <span
                                  key={rt.id}
                                  className={`neu-soft max-w-[138px] truncate rounded-full px-2.5 py-1 text-[11px] font-semibold ${
                                    rt.status === 'rework'
                                      ? 'text-rose-600'
                                      : rt.reviewStage === 'draft'
                                        ? 'text-sky-700'
                                        : 'text-violet-700'
                                  }`}
                                  title={`${rt.producerId}号 · ${rt.drama} ${rt.ep}`}
                                >
                                  {rt.producerId}号·{rt.ep || rt.drama}
                                </span>
                              ))
                            )}
                            {extraReviewTiles.length > 3 && (
                              <span className="rounded-full bg-slate-200/70 px-2 py-1 text-[10px] font-bold text-slate-500">
                                +{extraReviewTiles.length - 3}
                              </span>
                            )}
                          </div>
                        </>
                      ) : (
                        <>
                          <div className="flex items-center justify-between text-[11px] font-bold text-slate-400">
                            <span>排队工单</span>
                            <span>{queued.length > 0 ? `+${queued.length} 条待领` : '队列为空'}</span>
                          </div>
                          <div className="flex flex-wrap gap-1.5">
                            {queued.length === 0 ? (
                              <span className="rounded-full bg-slate-100/80 px-2.5 py-1 text-[11px] text-slate-400">
                                暂无排队
                              </span>
                            ) : (
                              queued.slice(0, 3).map((qt) => (
                                <button
                                  key={qt.id}
                                  type="button"
                                  onClick={() => setExpandedTaskId(expandedTaskId === qt.id ? null : qt.id)}
                                  className="neu-soft max-w-[138px] cursor-pointer truncate rounded-full px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:text-rose-500"
                                  title={`${qt.id} ${qt.drama}`}
                                >
                                  {qt.drama}
                                </button>
                              ))
                            )}
                            {queued.length > 3 && (
                              <span className="rounded-full bg-slate-200/70 px-2 py-1 text-[10px] font-bold text-slate-500">
                                +{queued.length - 3}
                              </span>
                            )}
                          </div>
                        </>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {/* Floating Issues & Auth Gates Drawer (only opens when clicked!) */}
          {issuesDrawerOpen && (
            <div className="neu-raised absolute right-5 top-16 z-30 flex max-h-[72%] w-[360px] flex-col gap-2.5 rounded-[24px] p-4">
              <div className="flex items-center justify-between border-b border-slate-200/70 pb-2">
                <span className="text-[13px] font-extrabold text-slate-900">
                  问题工单（{liveSnap?.issues?.length || 0}）
                </span>
                <button
                  type="button"
                  onClick={() => setIssuesDrawerOpen(false)}
                  className="cursor-pointer rounded-full px-2 py-0.5 text-[12px] font-semibold text-slate-400 hover:text-slate-700"
                >
                  收起
                </button>
              </div>
              <div className="thin-scroll flex flex-1 flex-col gap-2 overflow-y-auto pr-0.5">
                {(liveSnap?.issues || []).length === 0 ? (
                  <div className="neu-inset rounded-xl py-6 text-center text-[12px] text-slate-400">
                    当前无异常问题工单
                  </div>
                ) : (
                  (liveSnap?.issues || []).map((iss) => (
                    <div key={iss.id} className="neu-soft flex items-center justify-between gap-2 rounded-xl px-3 py-2">
                      <div className="min-w-0">
                        <div className="truncate text-[12px] font-bold text-slate-800">
                          #{iss.id} {iss.type || iss.title} · {iss.target || iss.node_id || '全局'}
                        </div>
                        <div className="truncate text-[10px] text-slate-500">{iss.desc_text || iss.detail}</div>
                      </div>
                      <span
                        className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold ${
                          iss.status === '已解决'
                            ? 'bg-emerald-100 text-emerald-700'
                            : 'bg-amber-100 text-amber-700'
                        }`}
                      >
                        {iss.status || '处理中'}
                      </span>
                    </div>
                  ))
                )}
              </div>
            </div>
          )}
        </section>
      )}

      {domain === 'comms' && (
        <CommsStreamView
          messages={messages}
          agents={agents}
          adminName={adminName}
          initialAgentFilter={initialCommsAgent}
          onChannelChange={onCommsAgentChange}
          onSendBroadcast={onSendBroadcast}
        />
      )}

      {domain === 'assets' && <AssetsInventoryView quotas={quotas} liveSnap={liveSnap} />}

      {domain === 'schedule' && (
        <ScheduleBackfillView
          manualTasks={manualTasks}
          backfills={backfills}
          accounts={tiktokAccounts}
          quotaDone={quotaDone}
          quotaTotal={quotaTotal}
          onPublishingChanged={onPublishingChanged}
          onToggleVideoStatus={onToggleVideoStatus}
        />
      )}

      {domain === 'nodes' && (
        <NodesAndManualView
          agents={agents}
          adminName={adminName}
          liveSnap={liveSnap}
          onOnboardAgent={onOnboardAgent}
          onToggleAgentDisabled={onToggleAgentDisabled}
          onDeleteAgent={onDeleteAgent}
          onRotateAgentToken={onRotateAgentToken}
          onChangeAgentRole={onChangeAgentRole}
          onPromoteMaster={onPromoteMaster}
          onSendBroadcast={onSendBroadcast}
        />
      )}
    </div>
  );
};
