import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowRight, Check, Copy, MoreHorizontal, Reply, Send, X } from 'lucide-react';
import type { AgentMessage, MuseAgent } from '../../types';

interface CommsStreamViewProps {
  messages: AgentMessage[];
  agents: MuseAgent[];
  adminName?: string;
  initialAgentFilter?: string | null;
  onChannelChange?: (agentId: string | null) => void;
  onSendBroadcast: (targetId: string, content: string, replyToId?: number) => void;
}

const DEFAULT_KIND_STYLE = { bg: '#E2E8F0', color: '#475569' };

const KIND_STYLES: Record<string, { bg: string; color: string }> = {
  dispatch: { bg: '#DBEAFE', color: '#2563EB' },
  deliver: { bg: '#D1FAE5', color: '#059669' },
  review_pass: { bg: '#D1FAE5', color: '#047857' },
  review_fail: { bg: '#FEE2E2', color: '#DC2626' },
  rework: { bg: '#FEF3C7', color: '#D97706' },
  alert: { bg: '#FEE2E2', color: '#DC2626' },
  broadcast: { bg: '#EDE9FE', color: '#7C3AED' },
  heartbeat: { bg: '#E2E8F0', color: '#475569' },
  progress: { bg: '#E0F2FE', color: '#0369A1' },
  report: { bg: '#E0F2FE', color: '#0369A1' },
  review: { bg: '#F3E8FF', color: '#7E22CE' },
  ack: { bg: '#F1F5F9', color: '#475569' },
  system: { bg: '#EDE9FE', color: '#6D28D9' },
};

export const CommsStreamView: React.FC<CommsStreamViewProps> = ({
  messages,
  agents,
  adminName = 'Admin',
  initialAgentFilter = null,
  onChannelChange,
  onSendBroadcast,
}) => {
  const [selectedChannel, setSelectedChannel] = useState<string>(initialAgentFilter || 'ALL');
  const [showHeartbeats, setShowHeartbeats] = useState(false);
  const [draftText, setDraftText] = useState('');
  const [hasUnreadBelow, setHasUnreadBelow] = useState(false);
  const [replyingTo, setReplyingTo] = useState<AgentMessage | null>(null);
  const [openMoreId, setOpenMoreId] = useState<string | null>(null);
  const [copiedMsgId, setCopiedMsgId] = useState<string | null>(null);
  const [expandedTrackerId, setExpandedTrackerId] = useState<string | null>(null);
  const [nudgedMsgIds, setNudgedMsgIds] = useState<Record<string, boolean>>({});
  const listRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const stickToBottomRef = useRef(true);
  const prevLastIdRef = useRef<string | null>(null);
  useEffect(() => {
    onChannelChange?.(selectedChannel === 'ALL' ? null : selectedChannel);
  }, [selectedChannel, onChannelChange]);

  // Build per-agent message stats for the left channel rail
  const channelStats = useMemo(() => {
    const map = new Map<string, { count: number; lastText: string; lastTime: string }>();
    for (const m of messages) {
      if (!showHeartbeats && m.kind === 'heartbeat') continue;
      const participants = [m.fromId, m.toId].filter((id) => id && id !== 'ALL' && id !== 'Delivery' && id !== adminName);
      for (const pid of participants) {
        const cur = map.get(pid);
        if (!cur) {
          map.set(pid, {
            count: 1,
            lastText: m.content.replace(/\s+/g, ' ').slice(0, 26),
            lastTime: m.timestamp,
          });
        } else {
          cur.count += 1;
        }
      }
    }
    return map;
  }, [messages, showHeartbeats]);

  const filteredMessages = useMemo(() => {
    return messages
      .filter((m) => {
        if (!showHeartbeats && m.kind === 'heartbeat') return false;
        if (selectedChannel === 'ALL') return true;
        return m.fromId === selectedChannel || m.toId === selectedChannel || m.toId === 'ALL';
      })
      .slice()
      .reverse(); // Chronological chat order (oldest top -> newest bottom)
  }, [messages, showHeartbeats, selectedChannel]);

  const activeChannelAgent = agents.find((a) => a.id === selectedChannel) || null;

  const getAvatar = (id: string) => {
    if (id === adminName || id === 'ALL' || id === 'Delivery') return null;
    const ag = agents.find((a) => a.id === id);
    return ag?.state === 'working' ? '/avatars/muse-working.png' : '/avatars/muse-idle.png';
  };

  const lastMsgId = filteredMessages.length ? filteredMessages[filteredMessages.length - 1].id : null;

  const scrollToBottom = (smooth = false) => {
    const el = listRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? 'smooth' : 'auto' });
    stickToBottomRef.current = true;
    setHasUnreadBelow(false);
  };

  // Always jump to bottom when switching channel
  useEffect(() => {
    stickToBottomRef.current = true;
    setHasUnreadBelow(false);
    const raf = requestAnimationFrame(() => scrollToBottom(false));
    return () => cancelAnimationFrame(raf);
  }, [selectedChannel]);

  // Auto-scroll to bottom on initial load & whenever new messages arrive while anchored near bottom
  useEffect(() => {
    if (!lastMsgId) return;
    const isNew = prevLastIdRef.current !== null && prevLastIdRef.current !== lastMsgId;
    const isInitial = prevLastIdRef.current === null;
    prevLastIdRef.current = lastMsgId;
    if (isInitial || stickToBottomRef.current) {
      const raf = requestAnimationFrame(() => scrollToBottom(!isInitial));
      return () => cancelAnimationFrame(raf);
    } else if (isNew) {
      setHasUnreadBelow(true);
    }
  }, [lastMsgId, filteredMessages.length]);

  const handleListScroll = () => {
    const el = listRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const nearBottom = distanceFromBottom < 140;
    stickToBottomRef.current = nearBottom;
    if (nearBottom && hasUnreadBelow) {
      setHasUnreadBelow(false);
    }
  };

  const formatMsgNum = (id: string) => id.replace(/^msg-/, '');

  const replyTargetId = useMemo(() => {
    if (!replyingTo) return selectedChannel;
    if (replyingTo.fromId && replyingTo.fromId !== adminName && replyingTo.fromId !== 'ALL') {
      return replyingTo.fromId;
    }
    if (replyingTo.toId && replyingTo.toId !== adminName) {
      return replyingTo.toId;
    }
    return selectedChannel;
  }, [replyingTo, selectedChannel, adminName]);

  const startReply = (m: AgentMessage) => {
    setReplyingTo(m);
    setOpenMoreId(null);
    requestAnimationFrame(() => inputRef.current?.focus());
  };

  const copyMessageText = (m: AgentMessage, text?: string) => {
    navigator.clipboard?.writeText(text ?? m.content);
    setCopiedMsgId(m.id);
    setOpenMoreId(null);
    setTimeout(() => setCopiedMsgId((prev) => (prev === m.id ? null : prev)), 1800);
  };

  const handleSend = (e: React.FormEvent) => {
    e.preventDefault();
    if (!draftText.trim()) return;
    stickToBottomRef.current = true;
    const rawBody = draftText.trim();
    if (replyingTo) {
      const msgNum = formatMsgNum(replyingTo.id);
      const quoteSnippet = replyingTo.content.replace(/\s+/g, ' ').slice(0, 80);
      const ellipsis = replyingTo.content.replace(/\s+/g, ' ').length > 80 ? '…' : '';
      const composed = `> 回复 #${msgNum}（${replyingTo.fromLabel}）：${quoteSnippet}${ellipsis}\n\n${rawBody}`;
      const numId = Number(msgNum);
      onSendBroadcast(replyTargetId, composed, Number.isFinite(numId) && numId > 0 ? numId : undefined);
      setReplyingTo(null);
    } else {
      onSendBroadcast(selectedChannel, rawBody);
    }
    setDraftText('');
  };

  return (
    <div className="flex h-full min-w-0 flex-1 gap-4">
      {/* LEFT CHANNEL RAIL (248px): Global Stream + Per-Muse Channels */}
      <aside className="neu-raised flex h-full w-[248px] shrink-0 flex-col gap-2.5 rounded-[26px] p-3.5 select-none">
        <div className="flex items-center justify-between px-1">
          <span className="text-[13px] font-bold text-slate-900">Agent 频道</span>
          <span className="rounded-full bg-blue-50 px-2 py-0.5 text-[10px] font-bold text-blue-600">
            {agents.length} 节点
          </span>
        </div>

        {/* All-Channel Entry */}
        <button
          type="button"
          onClick={() => setSelectedChannel('ALL')}
          className={`flex w-full cursor-pointer items-center justify-between rounded-2xl px-3 py-2.5 text-left transition-all ${
            selectedChannel === 'ALL'
              ? 'neu-inset text-rose-600'
              : 'neu-soft text-slate-700 hover:-translate-y-[1px]'
          }`}
        >
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-slate-900 text-[12px] font-bold text-white">
              全
            </span>
            <div className="leading-tight">
              <div className="text-[12px] font-bold">全局消息流</div>
              <div className="text-[10px] text-slate-400">查看所有 Agent 实时接力</div>
            </div>
          </div>
          <span className="rounded-full bg-white px-2 py-0.5 text-[10px] font-bold text-slate-600">
            {messages.length}
          </span>
        </button>

        {/* Per-Muse Channel List */}
        <div className="thin-scroll flex flex-1 flex-col gap-1.5 overflow-y-auto pr-0.5">
          {agents.map((a) => {
            const st = channelStats.get(a.id);
            const active = selectedChannel === a.id;
            return (
              <button
                key={a.id}
                type="button"
                onClick={() => setSelectedChannel(a.id)}
                className={`flex w-full cursor-pointer items-center justify-between gap-2 rounded-2xl px-2.5 py-2 text-left transition-all ${
                  active
                    ? 'neu-inset text-rose-600'
                    : 'hover:bg-white/60 text-slate-700'
                }`}
              >
                <div className="flex min-w-0 items-center gap-2">
                  <div className="relative shrink-0">
                    <img
                      src={a.state === 'working' ? '/avatars/muse-working.png' : '/avatars/muse-idle.png'}
                      alt={a.name}
                      className="h-8 w-8 rounded-full border border-white object-cover shadow-xs"
                    />
                    <span
                      className={`absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-[1.5px] border-white ${
                        a.state === 'working'
                          ? 'bg-emerald-500'
                          : a.state === 'auth_blocked'
                            ? 'bg-rose-500'
                            : a.state === 'rebooting'
                              ? 'bg-amber-400'
                              : 'bg-slate-300'
                      }`}
                    />
                  </div>
                  <div className="min-w-0 leading-tight">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate text-[12px] font-bold text-slate-800">
                        {a.id}号 · {a.roleLabel}
                      </span>
                      {a.inboxSync?.lagAlert && (
                        <span
                          className="shrink-0 rounded-full bg-rose-100 px-1.5 py-[0.5px] text-[9.5px] font-bold text-rose-600"
                          title={`收信游标落后 ${a.inboxSync.lagCount} 条`}
                        >
                          漏 {a.inboxSync.lagCount}
                        </span>
                      )}
                    </div>
                    <div className="truncate text-[10px] text-slate-400">
                      {st?.lastText || '暂无近期消息'}
                    </div>
                  </div>
                </div>
                {st && (
                  <span className="shrink-0 rounded-full bg-slate-200/80 px-1.5 py-[1px] text-[10px] font-bold text-slate-600">
                    {st.count}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </aside>

      {/* RIGHT CONVERSATION PANE: Natural Chat Bubbles + Bottom Broadcast Bar */}
      <section className="neu-raised flex h-full min-w-0 flex-1 flex-col rounded-[28px] p-4">
        {/* Conversation Header */}
        <div className="flex items-center justify-between border-b border-slate-200/70 pb-3">
          <div className="flex items-center gap-2.5">
            {activeChannelAgent ? (
              <img
                src={
                  activeChannelAgent.state === 'working'
                    ? '/avatars/muse-working.png'
                    : '/avatars/muse-idle.png'
                }
                alt={activeChannelAgent.name}
                className="h-9 w-9 rounded-full border-2 border-white object-cover shadow-xs"
              />
            ) : (
              <span className="flex h-9 w-9 items-center justify-center rounded-full bg-slate-900 text-[12px] font-bold text-white">
                全
              </span>
            )}
            <div className="leading-tight">
              <div className="text-[14px] font-bold text-slate-900">
                {activeChannelAgent
                  ? `${activeChannelAgent.id}号 · ${activeChannelAgent.roleLabel} 通信记录`
                  : '全局 Agent 消息流通'}
              </div>
              <div className="text-[11px] text-slate-500">
                左侧气泡为全部 Muse 节点（01 主控带红标区分） · 右侧气泡仅为你本人（{adminName}）发出的指令 · 共 {filteredMessages.length} 条
              </div>
            </div>
          </div>

          <label className="neu-inset flex shrink-0 cursor-pointer items-center gap-1.5 rounded-full px-3 py-1.5 text-[11px] font-semibold text-slate-600 select-none">
            <input
              type="checkbox"
              checked={showHeartbeats}
              onChange={(e) => setShowHeartbeats(e.target.checked)}
              className="accent-rose-500"
            />
            显示心跳/巡检
          </label>
        </div>

        {/* Bubble Stream */}
        <div className="relative flex min-h-0 flex-1 flex-col">
          <div
            ref={listRef}
            onScroll={handleListScroll}
            className="thin-scroll flex flex-1 flex-col gap-3 overflow-y-auto px-2 pb-6 pt-4"
          >
          {filteredMessages.map((m) => {
            const st = KIND_STYLES[m.kind] || DEFAULT_KIND_STYLE;
            const isMe = m.fromId === adminName;
            const currentMasterId = agents.find((a) => a.column === 'master')?.id || '01';
            const isMaster = m.fromId === currentMasterId;
            const fromAv = getAvatar(m.fromId);

            const msgNum = formatMsgNum(m.id);
            const rawContent = m.content || '';
            const quoteMatch = rawContent.match(/^>\s*(回复\s+[^\n]+)\n\n([\s\S]*)$/);
            const quoteLine = quoteMatch ? quoteMatch[1] : null;
            const mainContent = quoteMatch ? quoteMatch[2] : rawContent;

            return (
              <div
                key={m.id}
                className={`group flex w-full items-start gap-2.5 ${
                  isMe ? 'flex-row-reverse' : 'flex-row'
                }`}
              >
                {/* Avatar */}
                {fromAv ? (
                  <img
                    src={fromAv}
                    alt={m.fromLabel}
                    className={`mt-1 h-8 w-8 shrink-0 rounded-full border-2 object-cover shadow-xs ${
                      isMaster ? 'border-rose-400' : 'border-white'
                    }`}
                  />
                ) : (
                  <span className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-slate-900 text-[12px] font-bold text-white shadow-xs">
                    M
                  </span>
                )}

                {/* Bubble Container (constrained max-w so text is super readable!) */}
                <div
                  className={`flex max-w-[72%] flex-col gap-1 ${
                    isMe ? 'items-end' : 'items-start'
                  }`}
                >
                  {/* Sender -> Receiver + Kind + Time + ID */}
                  <div className="flex items-center gap-1.5 px-1 text-[11px]">
                    <span className={`font-bold ${isMaster ? 'text-rose-600' : 'text-slate-700'}`}>
                      {m.fromLabel}
                    </span>
                    <ArrowRight className="h-2.5 w-2.5 text-slate-400" />
                    <span className="font-semibold text-slate-500">{m.toLabel}</span>
                    <span
                      className="rounded-full px-2 py-[1px] text-[10px] font-bold"
                      style={{ backgroundColor: st.bg, color: st.color }}
                    >
                      {m.kindLabel}
                    </span>
                    <span className="font-mono text-[10px] text-slate-400">{m.timestamp}</span>
                    <span className="font-mono text-[10px] text-slate-300">#{msgNum}</span>
                  </div>

                  {/* Bubble + Hover Action Bar (Reply + More) */}
                  <div className={`flex items-center gap-1.5 ${isMe ? 'flex-row-reverse' : 'flex-row'}`}>
                    <div
                      className={`rounded-2xl px-4 py-2.5 text-[12px] leading-relaxed whitespace-pre-wrap break-words ${
                        isMe
                          ? 'rounded-tr-sm bg-rose-50/95 text-slate-900 border border-rose-200/80 shadow-xs'
                          : isMaster
                            ? 'rounded-tl-sm bg-blue-50/85 text-slate-800 border border-blue-200/70 shadow-xs'
                            : 'neu-soft rounded-tl-sm text-slate-700'
                      }`}
                    >
                      {quoteLine && (
                        <div className="mb-1.5 rounded-r-lg border-l-2 border-rose-300 bg-white/70 px-2.5 py-1 text-[11.5px] leading-snug text-slate-500">
                          {quoteLine}
                        </div>
                      )}
                      {mainContent}
                      {m.attachment && (
                        <div className="mt-2 rounded-lg bg-white/80 px-2.5 py-1 font-mono text-[11px] text-slate-500 border border-slate-200/60">
                          {m.attachment}
                        </div>
                      )}
                      {/* Broadcast Reply Tracker (only for Admin -> ALL broadcasts) */}
                      {m.broadcastTracker && m.broadcastTracker.total > 0 && (
                        <div className="mt-2.5 border-t border-rose-200/60 pt-2 text-[11px]">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-1.5">
                              <span
                                className={`rounded-full px-2 py-[1px] font-bold ${
                                  m.broadcastTracker.missing.length === 0
                                    ? 'bg-emerald-100 text-emerald-700'
                                    : 'bg-rose-100 text-rose-700'
                                }`}
                              >
                                已回 {m.broadcastTracker.replied.length} / {m.broadcastTracker.total}
                              </span>
                              {m.broadcastTracker.missing.length === 0 ? (
                                <span className="font-semibold text-emerald-700">全员已回 ✓</span>
                              ) : (
                                <span className="font-semibold text-rose-600">
                                  未回 {m.broadcastTracker.missing.length} 人
                                </span>
                              )}
                            </div>
                            <div className="flex items-center gap-1.5">
                              {m.broadcastTracker.missing.length > 0 && (
                                <button
                                  type="button"
                                  disabled={Boolean(nudgedMsgIds[m.id])}
                                  onClick={() => {
                                    const missingList = m.broadcastTracker?.missing || [];
                                    const bcNum = Number(msgNum);
                                    for (const miss of missingList) {
                                      onSendBroadcast(
                                        miss.id,
                                        `${miss.id} 号，广播 #${msgNum} 尚未收到你的回复，请确认是否已正常拉取 inbox 并立即定向回复一次（正文含 #${msgNum}）。`,
                                        Number.isFinite(bcNum) && bcNum > 0 ? bcNum : undefined
                                      );
                                    }
                                    setNudgedMsgIds((prev) => ({ ...prev, [m.id]: true }));
                                  }}
                                  className="cursor-pointer rounded-full bg-rose-500 px-2 py-[1px] text-[10.5px] font-bold text-white transition-opacity hover:bg-rose-600 disabled:opacity-50"
                                >
                                  {nudgedMsgIds[m.id] ? '已定向催办' : `催未回 (${m.broadcastTracker.missing.length})`}
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={() =>
                                  setExpandedTrackerId((prev) => (prev === m.id ? null : m.id))
                                }
                                className="cursor-pointer rounded-full bg-white/80 px-2 py-[1px] text-[10.5px] font-semibold text-slate-600 hover:text-slate-900"
                              >
                                {expandedTrackerId === m.id ? '收起明细' : '看明细'}
                              </button>
                            </div>
                          </div>

                          {m.broadcastTracker.missing.length > 0 && (
                            <div className="mt-1.5 flex flex-wrap items-center gap-1">
                              <span className="text-[10.5px] font-semibold text-rose-500">未回：</span>
                              {m.broadcastTracker.missing.map((miss) => (
                                <button
                                  key={miss.id}
                                  type="button"
                                  onClick={() => setSelectedChannel(miss.id)}
                                  className="cursor-pointer rounded-full border border-rose-200 bg-white px-2 py-[1px] text-[10.5px] font-bold text-rose-600 transition-colors hover:bg-rose-50"
                                  title={`切换到 ${miss.name} 频道排查`}
                                >
                                  {miss.id}号
                                </button>
                              ))}
                            </div>
                          )}

                          {expandedTrackerId === m.id && m.broadcastTracker.replied.length > 0 && (
                            <div className="mt-1.5 flex flex-wrap items-center gap-1 border-t border-rose-100/80 pt-1.5">
                              <span className="text-[10.5px] font-semibold text-emerald-600">已回：</span>
                              {m.broadcastTracker.replied.map((rep) => (
                                <button
                                  key={rep.id}
                                  type="button"
                                  onClick={() => setSelectedChannel(rep.id)}
                                  className="cursor-pointer rounded-full border border-emerald-200/80 bg-emerald-50/80 px-2 py-[1px] text-[10.5px] font-semibold text-emerald-700 hover:bg-emerald-100/70"
                                  title={`回执 #${rep.replyMsgId} (${rep.at})`}
                                >
                                  {rep.id}号 · {rep.at}
                                </button>
                              ))}
                            </div>
                          )}
                        </div>
                      )}
                    </div>

                    {/* Hover Actions: Circular Reply Button w/ Floating White Pill Tooltip + More (...) */}
                    <div
                      className={`relative flex shrink-0 items-center gap-1 transition-opacity duration-150 ${
                        openMoreId === m.id || copiedMsgId === m.id
                          ? 'opacity-100'
                          : 'opacity-0 group-hover:opacity-100'
                      }`}
                    >
                      <div className="group/reply relative">
                        <button
                          type="button"
                          onClick={() => startReply(m)}
                          aria-label="回复此消息"
                          className="flex h-8 w-8 cursor-pointer items-center justify-center rounded-full bg-slate-200/75 text-slate-600 transition-colors hover:bg-slate-200 hover:text-slate-900"
                        >
                          <Reply className="h-3.5 w-3.5" />
                        </button>
                        <span className="pointer-events-none absolute left-1/2 top-full z-20 mt-1.5 -translate-x-1/2 whitespace-nowrap rounded-xl border border-slate-100 bg-white px-2.5 py-1 text-[12px] font-medium text-slate-800 opacity-0 shadow-[0_4px_14px_rgba(15,23,42,0.1)] transition-opacity duration-150 group-hover/reply:opacity-100">
                          回复
                        </span>
                      </div>

                      <div className="relative">
                        <button
                          type="button"
                          onClick={() => setOpenMoreId((prev) => (prev === m.id ? null : m.id))}
                          aria-label="更多操作"
                          className="flex h-8 w-8 cursor-pointer items-center justify-center rounded-full text-slate-500 transition-colors hover:bg-slate-200/70 hover:text-slate-800"
                        >
                          {copiedMsgId === m.id ? (
                            <Check className="h-3.5 w-3.5 text-emerald-600" />
                          ) : (
                            <MoreHorizontal className="h-4 w-4" />
                          )}
                        </button>
                        {openMoreId === m.id && (
                          <>
                            <div className="fixed inset-0 z-20" onClick={() => setOpenMoreId(null)} />
                            <div
                              className={`absolute top-full z-30 mt-1 flex w-32 flex-col gap-0.5 rounded-xl border border-slate-100 bg-white p-1 text-[12px] font-medium text-slate-700 shadow-[0_8px_24px_rgba(15,23,42,0.12)] ${
                                isMe ? 'right-0' : 'left-0'
                              }`}
                            >
                              <button
                                type="button"
                                onClick={() => startReply(m)}
                                className="flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-slate-100"
                              >
                                <Reply className="h-3.5 w-3.5 text-slate-500" />
                                回复消息
                              </button>
                              <button
                                type="button"
                                onClick={() => copyMessageText(m)}
                                className="flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-slate-100"
                              >
                                <Copy className="h-3.5 w-3.5 text-slate-500" />
                                复制正文
                              </button>
                              <button
                                type="button"
                                onClick={() => copyMessageText(m, `#${msgNum}`)}
                                className="flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-slate-100"
                              >
                                <Copy className="h-3.5 w-3.5 text-slate-500" />
                                复制 #{msgNum}
                              </button>
                            </div>
                          </>
                        )}
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            );
          })}
          </div>
          {hasUnreadBelow && (
            <button
              type="button"
              onClick={() => scrollToBottom(true)}
              className="neu-coral absolute bottom-3 left-1/2 z-10 -translate-x-1/2 cursor-pointer rounded-full px-3.5 py-1.5 text-[12px] font-bold text-white shadow-md transition-transform hover:scale-105"
            >
              ↓ 有新消息，跳到底部
            </button>
          )}
        </div>

        {/* Reply Quote Preview Bar */}
        {replyingTo && (
          <div className="mb-2 flex items-center justify-between gap-2 rounded-2xl border border-rose-200/70 bg-rose-50/75 px-3.5 py-2 text-[12px]">
            <div className="flex min-w-0 items-center gap-2">
              <Reply className="h-3.5 w-3.5 shrink-0 text-rose-500" />
              <span className="shrink-0 font-bold text-rose-600">
                回复 {replyingTo.fromLabel}（#{formatMsgNum(replyingTo.id)}）
              </span>
              <span className="truncate text-slate-600">
                {replyingTo.content.replace(/\s+/g, ' ')}
              </span>
            </div>
            <button
              type="button"
              onClick={() => setReplyingTo(null)}
              aria-label="取消回复"
              className="flex h-5 w-5 shrink-0 cursor-pointer items-center justify-center rounded-full text-slate-400 transition-colors hover:bg-white hover:text-slate-700"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        {/* Bottom Pure Pull Broadcast / Directive Input */}
        <form
          onSubmit={handleSend}
          className="flex items-center gap-2.5 border-t border-slate-200/70 pt-3"
        >
          <span className="flex h-[38px] shrink-0 items-center gap-1.5 rounded-full bg-slate-900 px-3 text-[12px] font-bold text-white">
            <span>M</span>
            <span className="text-[11px] font-semibold text-slate-200">{adminName}</span>
          </span>
          <span className="neu-inset flex h-[38px] shrink-0 items-center rounded-full px-3 text-[12px] font-bold text-rose-500">
            → @{replyTargetId === 'ALL' ? '全体节点' : `${replyTargetId}号`}
          </span>
          <input
            ref={inputRef}
            type="text"
            value={draftText}
            onChange={(e) => setDraftText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape' && replyingTo) setReplyingTo(null);
            }}
            placeholder={
              replyingTo
                ? `回复 ${replyingTo.fromLabel} 的 #${formatMsgNum(replyingTo.id)} 消息（按 Esc 取消）...`
                : `向 ${selectedChannel === 'ALL' ? '全体节点' : `${selectedChannel}号`} 发送指令或审片批注（写入 Pure Pull 信箱，下轮 /poll 拉取）...`
            }
            className="neu-inset h-[38px] flex-1 rounded-full px-4 text-[12px] text-slate-800 placeholder:text-slate-400 outline-none"
          />
          <button
            type="submit"
            className="neu-coral flex h-[38px] shrink-0 cursor-pointer items-center gap-1.5 rounded-full px-5 text-[12px] font-bold text-white transition-transform hover:scale-[1.02]"
          >
            <Send className="h-3.5 w-3.5" />
            {replyingTo ? '回复' : '发送'}
          </button>
        </form>
      </section>
    </div>
  );
};
