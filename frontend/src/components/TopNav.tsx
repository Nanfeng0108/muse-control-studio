import React, { useState } from 'react';
import { Lock } from 'lucide-react';

export type MainTab = 'dispatch' | 'workspace';

interface TopNavProps {
  activeTab: MainTab;
  onTabChange: (tab: MainTab) => void;
  onLock?: () => void;
  adminName?: string;
}

export const TopNav: React.FC<TopNavProps> = ({ activeTab, onTabChange, onLock, adminName = 'Admin' }) => {
  const [menuOpen, setMenuOpen] = useState(false);

  return (
    <header className="relative z-30 flex h-[80px] w-full shrink-0 items-center justify-between px-9 select-none">
      {/* Left: Muse Logo Medallion + Brand */}
      <div className="flex items-center gap-3.5">
        <div className="neu-soft flex h-11 w-11 items-center justify-center rounded-full p-2">
          <img
            src="/muse-logo.png"
            alt="Muse"
            className="h-6 w-6 object-contain"
          />
        </div>
        <div className="flex flex-col leading-tight">
          <div className="flex items-center gap-1 text-[17px] font-extrabold tracking-tight">
            <span className="text-slate-900">MUSE</span>
            <span className="text-rose-500">/</span>
            <span className="text-rose-500">NEURAL</span>
          </div>
          <span className="text-[11px] font-medium tracking-wide text-slate-500">
            调度中枢 · Muse Control Studio
          </span>
        </div>
      </div>

      {/* Center: Strictly Centered Slim Elongated 2-Tab Embossed Pill */}
      <div className="neu-raised absolute left-1/2 flex h-[44px] w-[264px] -translate-x-1/2 items-center rounded-full p-1">
        <button
          type="button"
          onClick={() => onTabChange('dispatch')}
          className={`flex h-full flex-1 cursor-pointer items-center justify-center rounded-full text-[13px] transition-all duration-200 ${
            activeTab === 'dispatch'
              ? 'neu-inset font-bold text-rose-500'
              : 'font-semibold text-slate-500 hover:text-slate-800'
          }`}
        >
          调度台
        </button>
        <button
          type="button"
          onClick={() => onTabChange('workspace')}
          className={`flex h-full flex-1 cursor-pointer items-center justify-center rounded-full text-[13px] transition-all duration-200 ${
            activeTab === 'workspace'
              ? 'neu-inset font-bold text-rose-500'
              : 'font-semibold text-slate-500 hover:text-slate-800'
          }`}
        >
          工作台
        </button>
      </div>

      {/* Right: Minimal Circular M Avatar + Quick Lock Popover */}
      <div className="relative">
        <button
          type="button"
          onClick={() => setMenuOpen((v) => !v)}
          title={`${adminName} · 指挥官（点击可锁屏）`}
          className="flex h-10 w-10 cursor-pointer items-center justify-center rounded-full bg-slate-900 text-[13px] font-bold text-white shadow-[4px_4px_12px_rgba(15,23,42,0.22),-4px_-4px_10px_rgba(255,255,255,0.9)] transition-transform hover:scale-105"
        >
          {(adminName || 'A').charAt(0).toUpperCase()}
        </button>
        {menuOpen && (
          <>
            <div className="fixed inset-0 z-40" onClick={() => setMenuOpen(false)} />
            <div className="neu-raised absolute right-0 top-12 z-50 flex w-[184px] flex-col gap-1.5 rounded-2xl p-2.5">
              <div className="border-b border-slate-200/70 px-2 pb-2">
                <div className="text-[12px] font-bold text-slate-900">{adminName} · 指挥官</div>
                <div className="text-[10px] text-slate-400">已验证控制台会话</div>
              </div>
              <button
                type="button"
                onClick={() => {
                  setMenuOpen(false);
                  onLock?.();
                }}
                className="flex w-full cursor-pointer items-center gap-2 rounded-xl px-2.5 py-2 text-[11px] font-bold text-rose-500 transition-colors hover:bg-rose-50/70"
              >
                <Lock className="h-3.5 w-3.5" />
                锁定控制台 / 退出
              </button>
            </div>
          </>
        )}
      </div>
    </header>
  );
};
