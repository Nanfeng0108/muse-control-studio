import React, { memo } from 'react';
import { Handle, Position, type NodeProps } from '@xyflow/react';
import type { MuseAgent } from '../../types';

export interface MuseNodeData extends Record<string, unknown> {
  agent: MuseAgent;
  selected?: boolean;
  arcCompact?: boolean;
  isFirstReviewer?: boolean;
  displayColor?: string;
  onSelectAgent?: (agent: MuseAgent) => void;
}

const MuseFlowNodeComponent: React.FC<NodeProps> = ({ data }) => {
  const { agent, selected, arcCompact, isFirstReviewer, displayColor, onSelectAgent } =
    data as MuseNodeData;
  const isMaster = agent.column === 'master';
  const isReview = agent.column === 'review';
  const size = isMaster ? 80 : isReview ? 58 : arcCompact ? 34 : 48;
  const isWorking = agent.state === 'working';
  const isAlert = agent.state === 'auth_blocked';
  const isReboot = agent.state === 'rebooting';
  const isOnline = !agent.disabled && agent.health?.pollOk;
  const isSupply = agent.roleLabel === '供料';
  const resolvedAccent = displayColor || agent.accentColor;

  const strokeWidth = isAlert ? 2.6 : 2.3;
  const radius = size / 2 - strokeWidth / 2;
  const circumference = 2 * Math.PI * radius;
  const pct = isWorking ? (isMaster ? 100 : agent.progress) : 0;
  const dashOffset = circumference * (1 - pct / 100);

  const ringColor = isAlert
    ? '#EF4444'
    : isReboot
      ? '#F59E0B'
      : isWorking
        ? resolvedAccent
        : 'transparent';

  if (arcCompact && !isMaster && !isReview) {
    const pillRing = isAlert
      ? '#EF4444'
      : isReboot
        ? '#F59E0B'
        : isOnline
          ? isSupply
            ? '#F59E0B'
            : resolvedAccent
          : '#CBD5E1';

    return (
      <div
        onClick={() => onSelectAgent?.(agent)}
        title={agent.currentTaskTitle || `${agent.name} · ${isOnline ? '在线待命' : '离线'}`}
        className="group relative flex w-[110px] cursor-pointer items-center gap-1.5 select-none"
      >
        <Handle
          type="target"
          position={Position.Left}
          id="in"
          style={{ top: '50%', left: -2 }}
        />
        <Handle
          type="source"
          position={Position.Right}
          id="out"
          style={{ top: '50%', right: -2 }}
        />

        {/* Delicate 3D Ceramic Pearl Medallion */}
        <div className="relative flex shrink-0 items-center justify-center" style={{ width: size, height: size }}>
          {(selected || isAlert || isWorking) && (
            <div
              className={`pointer-events-none absolute -inset-1 rounded-full border ${
                isAlert
                  ? 'border-rose-400/80 pulse-alert'
                  : isWorking
                    ? 'border-blue-400/55 animate-pulse'
                    : 'border-rose-400/60'
              }`}
              style={isWorking && !isAlert ? { borderColor: `${pillRing}88` } : undefined}
            />
          )}
          <div
            className="relative flex items-center justify-center overflow-hidden rounded-full transition-transform duration-200 group-hover:scale-110"
            style={{
              width: size,
              height: size,
              padding: 2.5,
              background: '#EFF2F7',
              boxShadow: `0 0 0 1.8px ${pillRing}, 4px 4px 10px rgba(176, 191, 214, 0.52), -3px -3px 8px rgba(255, 255, 255, 0.92)`,
            }}
          >
            <div className="h-full w-full overflow-hidden rounded-full bg-white">
              <video
                key={isWorking ? 'work' : 'idle'}
                src={isWorking ? '/avatars/muse-working.mp4' : '/avatars/muse-idle.mp4'}
                poster={isWorking ? '/avatars/muse-working.png' : '/avatars/muse-idle.png'}
                autoPlay
                loop
                muted
                playsInline
                className={`h-full w-full object-cover ${isOnline ? '' : 'opacity-60 grayscale-[35%]'}`}
              />
            </div>
          </div>
          {isWorking && agent.progress > 0 && (
            <svg
              width={size + 4}
              height={size + 4}
              className="pointer-events-none absolute -inset-[2px] -rotate-90"
            >
              <circle
                cx={(size + 4) / 2}
                cy={(size + 4) / 2}
                r={(size + 4) / 2 - 1.5}
                fill="none"
                stroke={pillRing}
                strokeWidth={2.2}
                strokeLinecap="round"
                strokeDasharray={2 * Math.PI * ((size + 4) / 2 - 1.5)}
                strokeDashoffset={
                  2 * Math.PI * ((size + 4) / 2 - 1.5) * (1 - Math.min(100, agent.progress) / 100)
                }
                className="transition-all duration-500 ease-out"
              />
            </svg>
          )}
        </div>

        {/* Uniform Frosted Pill Label (fixed width so right arc stays razor-clean) */}
        <div
          className={`flex h-[23px] w-[70px] shrink-0 items-center justify-center gap-1 whitespace-nowrap rounded-full px-1.5 text-[10px] transition-all group-hover:scale-[1.04] ${
            isAlert
              ? 'border border-rose-200 bg-rose-50/95 font-bold text-rose-600'
              : isSupply
                ? 'border border-amber-200/80 bg-amber-50/92 font-bold text-amber-800'
                : isOnline
                  ? 'bg-white/92 font-bold text-slate-700'
                  : 'bg-white/75 font-medium text-slate-400'
          }`}
          style={{
            boxShadow:
              '0 3px 8px rgba(148, 163, 184, 0.18), 0 0 0 1px rgba(255, 255, 255, 0.92)',
          }}
        >
          <span
            className={`h-[5px] w-[5px] shrink-0 rounded-full ${isWorking ? 'animate-pulse' : ''}`}
            style={{
              backgroundColor: isAlert ? '#EF4444' : isOnline ? pillRing : '#CBD5E1',
            }}
          />
          <span>{isWorking && agent.progress > 0 ? `${agent.id} · ${agent.progress}%` : agent.name}</span>
        </div>
      </div>
    );
  }

  const ceramicRing = isAlert
    ? '#EF4444'
    : isReboot
      ? '#F59E0B'
      : isMaster
        ? '#F43F5E'
        : isReview
          ? isOnline
            ? '#8B5CF6'
            : '#CBD5E1'
          : isOnline
            ? resolvedAccent
            : '#CBD5E1';

  return (
    <div
      onClick={() => onSelectAgent?.(agent)}
      className="group relative flex cursor-pointer flex-col items-center select-none"
      style={{ width: size + 28 }}
    >
      {/* Top Column Title for Master & First Reviewer */}
      {isMaster && (
        <span className="mb-1.5 text-[11px] font-semibold leading-[16px] tracking-wide text-slate-500">
          主控调度
        </span>
      )}
      {isFirstReviewer && isReview && (
        <span className="mb-1.5 text-[11px] font-semibold leading-[16px] tracking-wide text-slate-500">
          审核集群
        </span>
      )}

      {/* Medallion Container */}
      <div className="relative flex items-center justify-center" style={{ width: size, height: size }}>
        {/* Unified React Flow Handles — pixel-exact center left/right */}
        {!isMaster && (
          <Handle
            type="target"
            position={Position.Left}
            id="in"
            style={{ top: '50%', left: -1 }}
          />
        )}
        <Handle
          type="source"
          position={Position.Right}
          id="out"
          style={{ top: '50%', right: -1 }}
        />

        {/* Selection / Alert Halo */}
        {(selected || isAlert) && (
          <div
            className={`pointer-events-none absolute -inset-1.5 rounded-full border ${
              isAlert ? 'border-rose-400/70 pulse-alert' : 'border-rose-400/50'
            }`}
          />
        )}

        {/* Base Ceramic Medallion */}
        <div
          className="relative flex items-center justify-center overflow-hidden rounded-full transition-transform duration-200 group-hover:scale-105"
          style={{
            width: size,
            height: size,
            padding: Math.max(3, Math.round(size * 0.08)),
            background: '#EFF2F7',
            boxShadow: `0 0 0 2px ${ceramicRing}, 6px 6px 14px rgba(176, 191, 214, 0.52), -5px -5px 12px rgba(255, 255, 255, 0.92)`,
          }}
        >
          <div className="h-full w-full overflow-hidden rounded-full bg-white">
            <video
              key={isWorking ? 'work' : 'idle'}
              src={isWorking ? '/avatars/muse-working.mp4' : '/avatars/muse-idle.mp4'}
              poster={isWorking ? '/avatars/muse-working.png' : '/avatars/muse-idle.png'}
              autoPlay
              loop
              muted
              playsInline
              className={`h-full w-full object-cover ${isOnline || isMaster ? '' : 'opacity-60 grayscale-[35%]'}`}
            />
          </div>
        </div>

        {/* Circular SVG Progress Arc / Alert Ring (for active progress) */}
        {!isMaster && (isWorking || isAlert || isReboot) && (
          <svg
            width={size}
            height={size}
            className="pointer-events-none absolute inset-0 -rotate-90"
          >
            <circle
              cx={size / 2}
              cy={size / 2}
              r={radius}
              fill="none"
              stroke={isAlert ? '#FECACA' : isReboot ? '#FDE68A' : '#E2E8F0'}
              strokeWidth={strokeWidth}
            />
            <circle
              cx={size / 2}
              cy={size / 2}
              r={radius}
              fill="none"
              stroke={ringColor}
              strokeWidth={strokeWidth}
              strokeLinecap="round"
              strokeDasharray={isAlert || isReboot ? undefined : circumference}
              strokeDashoffset={isAlert || isReboot ? 0 : dashOffset}
              className="transition-all duration-700 ease-out"
            />
          </svg>
        )}

        {/* Unified Anchor Dot on Master Right & Reviewer Left */}
        {isMaster && (
          <span
            className="pointer-events-none absolute right-[-4px] top-1/2 z-20 h-[8px] w-[8px] -translate-y-1/2 rounded-full border-[1.5px] border-white bg-rose-500 shadow-sm"
          />
        )}
        {isReview && (
          <span
            className="pointer-events-none absolute left-[-4px] top-1/2 z-20 h-[7px] w-[7px] -translate-y-1/2 rounded-full border-[1.5px] border-white shadow-sm"
            style={{ backgroundColor: isOnline ? '#8B5CF6' : '#CBD5E1' }}
          />
        )}

        {/* Corner Status Badge (! for AUTH_BLOCKED, ↻ for VM Reboot) */}
        {(isAlert || isReboot) && (
          <span
            className={`absolute -right-0.5 -top-0.5 z-20 flex h-4 w-4 items-center justify-center rounded-full border-[1.5px] border-white text-[9px] font-extrabold text-white shadow-sm ${
              isAlert ? 'bg-rose-500' : 'bg-amber-500'
            }`}
          >
            {isAlert ? '!' : '↻'}
          </span>
        )}
      </div>

      {/* Bottom Embossed Pill Label */}
      <div
        className={`neu-badge -mt-1.5 z-10 flex items-center justify-center whitespace-nowrap rounded-full px-2.5 py-[2px] text-[10.5px] transition-colors ${
          isAlert
            ? '!border-rose-200 !bg-rose-50 font-bold text-rose-600'
            : isReboot
              ? '!border-amber-200 !bg-amber-50 font-bold text-amber-600'
              : isOnline || isMaster
                ? 'font-bold text-slate-700'
                : 'font-medium text-slate-400'
        }`}
      >
        {agent.name}
      </div>
    </div>
  );
};

export const MuseFlowNode = memo(MuseFlowNodeComponent);
