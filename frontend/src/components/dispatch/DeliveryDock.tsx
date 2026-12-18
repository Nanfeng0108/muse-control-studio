import React, { useState } from 'react';
import type { DeliveryFeedItem } from '../../types';

interface DeliveryDockProps {
  feed: DeliveryFeedItem[];
  quotaDone: number;
  quotaTotal: number;
  rawPoolCount: number;
  finishedCount: number;
  blockedCount: number;
  onOpenWorkspace: () => void;
  onSelectFeedItem?: (item: DeliveryFeedItem) => void;
}

export const DeliveryDock: React.FC<DeliveryDockProps> = ({
  feed,
  quotaDone,
  quotaTotal,
  rawPoolCount,
  finishedCount,
  blockedCount,
  onOpenWorkspace,
  onSelectFeedItem,
}) => {
  const [filter, setFilter] = useState<'all' | 'upload' | 'blocked'>('all');

  const filtered = feed.filter((item) => {
    if (filter === 'all') return true;
    if (filter === 'upload') return item.category === 'upload';
    if (filter === 'blocked') return item.category === 'blocked';
    return true;
  });

  const uploadCount = feed.filter((f) => f.category === 'upload').length;

  return (
    <aside className="neu-raised relative z-20 flex h-[620px] w-[344px] shrink-0 flex-col gap-2.5 rounded-[28px] p-4 select-none">
      {/* Unified Coral Entry Anchor Dot on Left Center Border */}
      <span className="pointer-events-none absolute -left-[5px] top-1/2 z-30 h-[9px] w-[9px] -translate-y-1/2 rounded-full border-[1.8px] border-white bg-rose-500 shadow-[0_0_8px_rgba(239,68,68,0.5)]" />

      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-[16px] font-bold tracking-tight text-slate-900">交付中心</h2>
          <p className="text-[10px] font-medium text-slate-500">实时交付与代理回填流</p>
        </div>
        <div className="neu-inset rounded-full px-2.5 py-1 text-[10px] font-bold text-rose-500">
          今日 {quotaDone} / {quotaTotal}
        </div>
      </div>

      {/* Compact 4-Col Two-Tier Inventory Strip */}
      <div className="grid grid-cols-4 gap-1.5">
        {[
          { label: '原片', value: rawPoolCount, color: 'text-indigo-500' },
          { label: '成片', value: finishedCount, color: 'text-emerald-500' },
          { label: '交付', value: quotaDone, color: 'text-blue-600' },
          { label: '拦截', value: blockedCount, color: 'text-rose-500' },
        ].map((k) => (
          <div
            key={k.label}
            className="neu-inset flex h-[48px] flex-col items-center justify-center rounded-xl"
          >
            <span className="text-[9px] font-semibold text-slate-500">{k.label}</span>
            <span className={`text-[15px] font-extrabold leading-tight ${k.color}`}>
              {k.value}
            </span>
          </div>
        ))}
      </div>

      {/* Compact Filter Bar */}
      <div className="neu-inset grid h-[28px] grid-cols-3 gap-0.5 rounded-full p-0.5">
        {[
          { key: 'all' as const, label: `全部 (${feed.length})` },
          { key: 'upload' as const, label: `直传 (${uploadCount})` },
          { key: 'blocked' as const, label: `拦截 (${blockedCount})` },
        ].map((f) => (
          <button
            key={f.key}
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              setFilter(f.key);
            }}
            className={`cursor-pointer rounded-full text-[10px] transition-all ${
              filter === f.key
                ? 'neu-soft font-bold text-slate-900'
                : 'font-medium text-slate-500 hover:text-slate-700'
            }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {/* High-Density 38px Live Telemetry Feed */}
      <div className="thin-scroll flex flex-1 flex-col gap-1.5 overflow-y-auto pr-0.5">
        {filtered.map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onSelectFeedItem?.(item);
            }}
            className="neu-soft flex h-[38px] w-full shrink-0 cursor-pointer items-center justify-between gap-2 rounded-[11px] px-2.5 text-left transition-transform duration-150 hover:-translate-y-[1px]"
          >
            <div className="flex min-w-0 items-center gap-2">
              <span
                className="h-1.5 w-1.5 shrink-0 rounded-full"
                style={{ backgroundColor: item.dotColor }}
              />
              <div className="min-w-0 leading-tight">
                <div className="truncate text-[11px] font-bold text-slate-800">{item.title}</div>
                <div className="truncate text-[9px] font-medium text-slate-500">{item.subtitle}</div>
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              <span
                className="rounded-full px-2 py-[2px] text-[9px] font-bold"
                style={{ backgroundColor: item.tagBg, color: item.tagColor }}
              >
                {item.tag}
              </span>
              <span className="w-6 text-right text-[9px] font-medium text-slate-400">
                {item.timeAgo}
              </span>
            </div>
          </button>
        ))}
      </div>

      {/* Footer Button */}
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          onOpenWorkspace();
        }}
        className="neu-inset flex h-[30px] w-full shrink-0 cursor-pointer items-center justify-center rounded-full text-[10px] font-semibold text-slate-600 transition-colors hover:text-rose-500"
      >
        实时滚动 · 展开全部 {quotaDone} 条流水 →
      </button>
    </aside>
  );
};
