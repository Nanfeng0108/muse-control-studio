import React, { useEffect, useRef, useState } from 'react';
import { Send, X } from 'lucide-react';
import type { AgentMessage, MuseAgent } from '../../types';

interface MasterChatDrawerProps {
  master: MuseAgent;
  messages: AgentMessage[];
  adminName?: string;
  onClose: () => void;
  onSendToMaster: (content: string) => void;
}

export const MasterChatDrawer: React.FC<MasterChatDrawerProps> = ({
  master,
  messages,
  adminName = 'Admin',
  onClose,
  onSendToMaster,
}) => {
  const [draft, setDraft] = useState('');
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const masterMessages = messages
    .filter(
      (m) =>
        m.kind !== 'heartbeat' &&
        (m.fromId === master.id || m.toId === master.id || m.toId === 'ALL')
    )
    .slice(0, 24)
    .reverse();

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [masterMessages.length]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!draft.trim()) return;
    onSendToMaster(draft.trim());
    setDraft('');
  };

  return (
    <div className="neu-raised z-30 my-2 flex w-[356px] shrink-0 flex-col rounded-[26px] p-4 select-none">
      {/* Header */}
      <div className="flex items-center justify-between border-b border-slate-200/70 pb-3">
        <div className="flex items-center gap-2.5">
          <div className="relative h-10 w-10 overflow-hidden rounded-full border-2 border-rose-400 bg-white shadow-xs">
            <img
              src="/avatars/muse-working.png"
              alt={`${master.id} 主脑`}
              className="h-full w-full object-cover"
            />
          </div>
          <div className="leading-tight">
            <div className="flex items-center gap-1.5 text-[14px] font-bold text-slate-900">
              <span>{master.id} · 主脑</span>
              <span className="h-2 w-2 rounded-full bg-emerald-500" />
            </div>
            <div className="text-[10px] font-medium text-slate-500">
              Pure Pull 信箱 · 2m 自动拉取执行
            </div>
          </div>
        </div>

        <button
          type="button"
          onClick={onClose}
          className="neu-soft flex h-7 w-7 cursor-pointer items-center justify-center rounded-full text-slate-400 hover:text-slate-700"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* Chat Stream */}
      <div className="thin-scroll flex flex-1 flex-col gap-2.5 overflow-y-auto px-0.5 py-3">
        {masterMessages.map((m) => {
          const isMe = m.fromId === adminName;
          return (
            <div
              key={m.id}
              className={`flex w-full items-start gap-2 ${
                isMe ? 'flex-row-reverse' : 'flex-row'
              }`}
            >
              {isMe ? (
                <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-slate-900 text-[9px] font-bold text-white">
                  M
                </span>
              ) : (
                <img
                  src="/avatars/muse-working.png"
                  alt={m.fromLabel}
                  className={`mt-0.5 h-6 w-6 shrink-0 rounded-full border object-cover ${
                    m.fromId === master.id ? 'border-rose-400' : 'border-white'
                  }`}
                />
              )}

              <div
                className={`flex max-w-[82%] flex-col gap-0.5 ${
                  isMe ? 'items-end' : 'items-start'
                }`}
              >
                <div className="flex items-center gap-1 px-1 text-[9px] text-slate-400">
                  <span className="font-bold text-slate-600">{m.fromLabel}</span>
                  <span>→ {m.toLabel}</span>
                  <span className="font-mono">{m.timestamp}</span>
                </div>
                <div
                  className={`rounded-2xl px-3 py-2 text-[11px] leading-relaxed whitespace-pre-wrap break-words ${
                    isMe
                      ? 'rounded-tr-sm border border-rose-200/80 bg-rose-50/95 text-slate-900'
                      : m.fromId === master.id
                        ? 'rounded-tl-sm border border-blue-200/70 bg-blue-50/85 text-slate-800'
                        : 'neu-soft rounded-tl-sm text-slate-700'
                  }`}
                >
                  {m.content}
                </div>
              </div>
            </div>
          );
        })}
        <div ref={bottomRef} />
      </div>

      {/* Bottom Input */}
      <form onSubmit={handleSubmit} className="flex items-center gap-2 border-t border-slate-200/70 pt-2.5">
        <input
          type="text"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder={`以 ${adminName} 给 ${master.id} 主脑下指令...`}
          className="neu-inset h-[36px] flex-1 rounded-full px-3.5 text-[11px] text-slate-800 placeholder:text-slate-400 outline-none"
        />
        <button
          type="submit"
          className="neu-coral flex h-[36px] w-[36px] shrink-0 cursor-pointer items-center justify-center rounded-full text-white transition-transform hover:scale-105"
          title={`发送指令给 ${master.id} 主脑`}
        >
          <Send className="h-3.5 w-3.5" />
        </button>
      </form>
    </div>
  );
};
