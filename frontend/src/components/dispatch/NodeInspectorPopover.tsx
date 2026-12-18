import React from 'react';
import { X } from 'lucide-react';
import type { AgentMessage, MuseAgent } from '../../types';

interface NodeInspectorPopoverProps {
  agent: MuseAgent;
  messages: AgentMessage[];
  onClose: () => void;
  onMarkAuthorized: (agentId: string) => void;
  onReassignTask: (agentId: string) => void;
  onOpenComms: (agentId: string) => void;
}

export const NodeInspectorPopover: React.FC<NodeInspectorPopoverProps> = ({
  agent,
  messages,
  onClose,
  onMarkAuthorized,
  onReassignTask,
  onOpenComms,
}) => {
  const recentMsgs = messages
    .filter((m) => m.fromId === agent.id || m.toId === agent.id)
    .slice(0, 3);

  const stateTag =
    agent.state === 'auth_blocked'
      ? { text: '待人工授权', bg: 'bg-rose-100', color: 'text-rose-600' }
      : agent.state === 'rebooting'
        ? { text: 'VM 换机自愈中', bg: 'bg-amber-100', color: 'text-amber-700' }
        : agent.state === 'working'
          ? { text: `干活中 · ${agent.progress}%`, bg: 'bg-emerald-100', color: 'text-emerald-700' }
          : { text: '待命空闲', bg: 'bg-slate-200', color: 'text-slate-600' };

  return (
    <div className="neu-raised z-30 my-auto flex w-[292px] shrink-0 flex-col gap-3 rounded-[24px] p-4 animate-in fade-in duration-150">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2.5">
          <div className="h-9 w-9 overflow-hidden rounded-full border-2 border-white bg-white shadow-sm">
            <img
              src={agent.state === 'working' ? '/avatars/muse-working.png' : '/avatars/muse-idle.png'}
              alt={agent.name}
              className="h-full w-full object-cover"
            />
          </div>
          <div>
            <div className="text-[13px] font-bold text-slate-900">
              {agent.id}号 · 地面真相
            </div>
            <div className="text-[10px] font-medium text-slate-500">
              {agent.roleLabel} · VM 运行 {agent.health.vmUptimeMin}m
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

      {/* Status + 3-Dim Health Strip */}
      <div className="flex items-center justify-between">
        <span className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold ${stateTag.bg} ${stateTag.color}`}>
          {stateTag.text}
        </span>
        <span className="text-[10px] font-medium text-slate-400">
          {agent.attemptId || '无活跃 attempt'}
        </span>
      </div>

      <div className="neu-inset flex flex-col gap-1 rounded-xl px-3 py-2 text-[10px] font-semibold">
        <div className="flex items-center justify-between">
          <span className={agent.health.pollOk ? 'text-emerald-600' : 'text-rose-500'}>
            活跃 {agent.health.pollOk ? (agent.health.pollAgeSec < 60 ? `${agent.health.pollAgeSec}s前` : `${Math.floor(agent.health.pollAgeSec / 60)}m前`) : '超时(>15m)'}
          </span>
          <span className={agent.health.workOk ? 'text-emerald-600' : 'text-rose-500'}>
            {agent.health.pid ? `PID ${agent.health.pid}` : '连接器模式'}
          </span>
          <span className="text-slate-600">磁盘 {agent.health.diskFreeGb}G</span>
        </div>
        <div className="flex items-center justify-between font-mono text-[9px] font-medium text-slate-400">
          <span>最后Poll: {agent.health.lastPollAt || agent.health.lastHeartbeatAt || '—'}</span>
          <span>最后消息: {agent.health.lastMessageAt || '—'}</span>
        </div>
      </div>

      {/* Current Task / Blocker */}
      <div className="flex flex-col gap-1 text-[11px]">
        <div className="font-semibold text-slate-800">
          {agent.currentTaskTitle || '当前无在途任务（可自动领队列下一部）'}
        </div>
        {agent.blockerNote ? (
          <div className="rounded-xl bg-rose-50 px-2.5 py-1.5 text-[10px] font-medium text-rose-600">
            {agent.blockerNote}
          </div>
        ) : (
          <div className="text-[10px] text-slate-500">
            任务号：{agent.currentTaskId || '—'} · 已耗时 {agent.elapsedMin}m
          </div>
        )}
      </div>

      {/* Recent Peer Messages */}
      {recentMsgs.length > 0 && (
        <div className="flex flex-col gap-1.5 border-t border-slate-200/70 pt-2">
          <div className="flex items-center justify-between text-[10px] font-semibold text-slate-500">
            <span>最近消息流通</span>
            <button
              type="button"
              onClick={() => onOpenComms(agent.id)}
              className="cursor-pointer text-blue-600 hover:underline"
            >
              全部流转 →
            </button>
          </div>
          {recentMsgs.map((m) => (
            <div key={m.id} className="neu-soft rounded-xl px-2.5 py-1.5 text-[10px] leading-snug">
              <div className="font-bold text-slate-700">
                {m.fromLabel} → {m.toLabel} · <span className="text-blue-600">{m.kindLabel}</span>
              </div>
              <div className="line-clamp-2 text-slate-500">{m.content}</div>
            </div>
          ))}
        </div>
      )}

      {/* Actions */}
      <div className="flex items-center gap-2 pt-0.5">
        {agent.state === 'auth_blocked' ? (
          <button
            type="button"
            onClick={() => onMarkAuthorized(agent.id)}
            className="neu-coral flex-1 cursor-pointer rounded-full py-1.5 text-[11px] font-bold text-white"
          >
            标记已亲口授权
          </button>
        ) : (
          <button
            type="button"
            onClick={() => onOpenComms(agent.id)}
            className="neu-coral flex-1 cursor-pointer rounded-full py-1.5 text-[11px] font-bold text-white"
          >
            向 {agent.id}号 发指令
          </button>
        )}
        <button
          type="button"
          onClick={() => onReassignTask(agent.id)}
          className="neu-soft flex-1 cursor-pointer rounded-full py-1.5 text-[11px] font-semibold text-slate-600 hover:text-slate-900"
        >
          换号重派
        </button>
      </div>
    </div>
  );
};
