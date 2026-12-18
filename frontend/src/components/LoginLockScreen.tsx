import React, { useState } from 'react';
import { Eye, EyeOff, Lock, ShieldCheck } from 'lucide-react';
import { api, saveToken } from '../data/apiClient';

interface LoginLockScreenProps {
  onUnlock: (remember: boolean) => void;
}

export const LoginLockScreen: React.FC<LoginLockScreenProps> = ({ onUnlock }) => {
  const [password, setPassword] = useState('');
  const [showPwd, setShowPwd] = useState(false);
  const [remember, setRemember] = useState(true);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [shaking, setShaking] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!password) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.login(password, remember);
      saveToken(res.token, remember);
      onUnlock(remember);
    } catch (err: any) {
      setError(err?.message || '访问密码错误，请重试');
      setShaking(true);
      setTimeout(() => setShaking(false), 420);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex h-screen w-screen items-center justify-center bg-[#F1F5F9] p-6 select-none">
      <div
        className={`neu-raised flex w-full max-w-[396px] flex-col items-center rounded-[32px] px-9 py-10 transition-transform ${
          shaking ? 'translate-x-1.5' : ''
        }`}
      >
        {/* Brand Medallion */}
        <div className="neu-soft mb-4 flex h-16 w-16 items-center justify-center rounded-full p-3">
          <img src="/muse-logo.png" alt="Muse" className="h-9 w-9 object-contain" />
        </div>

        <div className="flex items-center gap-1 text-[20px] font-extrabold tracking-tight">
          <span className="text-slate-900">MUSE</span>
          <span className="text-rose-500">/</span>
          <span className="text-rose-500">NEURAL</span>
        </div>
        <p className="mt-1 text-[11px] font-medium tracking-wide text-slate-500">
          调度中枢 · 控制台访问验证
        </p>

        <form onSubmit={handleSubmit} className="mt-7 flex w-full flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <label className="pl-2 text-[11px] font-bold text-slate-600">
              管理员密码
            </label>
            <div className="neu-inset flex h-[44px] items-center gap-2 rounded-full px-4">
              <Lock className="h-3.5 w-3.5 shrink-0 text-slate-400" />
              <input
                type={showPwd ? 'text' : 'password'}
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                  if (error) setError(null);
                }}
                placeholder="请输入控制台访问密码"
                autoFocus
                className="w-full bg-transparent text-[13px] font-semibold text-slate-800 placeholder:font-normal placeholder:text-slate-400 outline-none"
              />
              <button
                type="button"
                onClick={() => setShowPwd((v) => !v)}
                className="cursor-pointer text-slate-400 transition-colors hover:text-slate-700"
                title={showPwd ? '隐藏密码' : '显示密码'}
              >
                {showPwd ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
              </button>
            </div>
            {error && (
              <span className="pl-2 text-[11px] font-semibold text-rose-500">
                {error}
              </span>
            )}
          </div>

          <label className="flex cursor-pointer items-center justify-between px-1 text-[11px] font-medium text-slate-500">
            <span className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={remember}
                onChange={(e) => setRemember(e.target.checked)}
                className="h-3.5 w-3.5 accent-rose-500"
              />
              本机保持登录状态
            </span>
            <span className="flex items-center gap-1 text-[10px] text-emerald-600">
              <ShieldCheck className="h-3 w-3" /> 管理员专属
            </span>
          </label>

          <button
            type="submit"
            disabled={loading}
            className="neu-coral mt-1 flex h-[44px] w-full cursor-pointer items-center justify-center rounded-full text-[13px] font-bold text-white transition-transform hover:scale-[1.01] active:scale-[0.99] disabled:opacity-60"
          >
            {loading ? '正在验证会话...' : '解锁进入调度台'}
          </button>
        </form>
      </div>
    </div>
  );
};
