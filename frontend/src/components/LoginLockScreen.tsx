import React, { useEffect, useState } from 'react';
import { Eye, EyeOff, KeyRound, Lock, ShieldCheck, Sparkles } from 'lucide-react';
import { api, saveToken } from '../data/apiClient';

interface LoginLockScreenProps {
  onUnlock: (remember: boolean) => void;
}

export const LoginLockScreen: React.FC<LoginLockScreenProps> = ({ onUnlock }) => {
  const [setupRequired, setSetupRequired] = useState(false);
  const [statusLoaded, setStatusLoaded] = useState(false);
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showPwd, setShowPwd] = useState(false);
  const [remember, setRemember] = useState(true);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [shaking, setShaking] = useState(false);

  useEffect(() => {
    let active = true;
    api
      .authStatus()
      .then((res) => {
        if (!active) return;
        setSetupRequired(Boolean(res?.setupRequired));
      })
      .catch(() => {
        // Fallback to standard login mode if status check fails
      })
      .finally(() => {
        if (active) setStatusLoaded(true);
      });
    return () => {
      active = false;
    };
  }, []);

  const triggerShake = (msg: string) => {
    setError(msg);
    setShaking(true);
    setTimeout(() => setShaking(false), 420);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!password) return;

    if (setupRequired) {
      if (password.trim().length < 8) {
        triggerShake('管理员密码至少需要 8 位字符');
        return;
      }
      if (password.trim() !== confirmPassword.trim()) {
        triggerShake('两次输入的密码不一致');
        return;
      }
    }

    setLoading(true);
    setError(null);
    try {
      const res = setupRequired
        ? await api.setup(password.trim(), confirmPassword.trim(), remember)
        : await api.login(password, remember);
      saveToken(res.token, remember);
      onUnlock(remember);
    } catch (err: any) {
      triggerShake(err?.message || (setupRequired ? '初始化失败，请重试' : '访问密码错误，请重试'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex h-screen w-screen items-center justify-center bg-[#F1F5F9] p-6 select-none">
      <div
        className={`neu-raised flex w-full max-w-[412px] flex-col items-center rounded-[32px] px-9 py-10 transition-transform ${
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
          {setupRequired ? '调度中枢 · 首次启动初始化' : '调度中枢 · 控制台访问验证'}
        </p>

        {setupRequired && (
          <div className="mt-4 flex w-full items-start gap-2 rounded-2xl border border-rose-200/80 bg-rose-50/70 px-3.5 py-2.5 text-[11px] leading-relaxed text-rose-800">
            <Sparkles className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-500" />
            <span>
              检测到首次部署，请设置控制台管理员密码（至少 8 位）。保存后立即进入；后续也可在环境变量 <code className="rounded bg-white/80 px-1 py-0.5 font-mono text-[10px]">MUSE_ADMIN_PASSWORD</code> 中重置。
            </span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="mt-6 flex w-full flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <label className="pl-2 text-[11px] font-bold text-slate-600">
              {setupRequired ? '设置管理员密码' : '管理员密码'}
            </label>
            <div className="neu-inset flex h-[44px] items-center gap-2 rounded-full px-4">
              {setupRequired ? (
                <KeyRound className="h-3.5 w-3.5 shrink-0 text-slate-400" />
              ) : (
                <Lock className="h-3.5 w-3.5 shrink-0 text-slate-400" />
              )}
              <input
                type={showPwd ? 'text' : 'password'}
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                  if (error) setError(null);
                }}
                placeholder={setupRequired ? '请设置至少 8 位管理员密码' : '请输入控制台访问密码'}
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
          </div>

          {setupRequired && (
            <div className="flex flex-col gap-1.5">
              <label className="pl-2 text-[11px] font-bold text-slate-600">
                确认管理员密码
              </label>
              <div className="neu-inset flex h-[44px] items-center gap-2 rounded-full px-4">
                <Lock className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                <input
                  type={showPwd ? 'text' : 'password'}
                  value={confirmPassword}
                  onChange={(e) => {
                    setConfirmPassword(e.target.value);
                    if (error) setError(null);
                  }}
                  placeholder="请再次输入密码确认"
                  className="w-full bg-transparent text-[13px] font-semibold text-slate-800 placeholder:font-normal placeholder:text-slate-400 outline-none"
                />
              </div>
            </div>
          )}

          {error && (
            <span className="-mt-1 pl-2 text-[11px] font-semibold text-rose-500">
              {error}
            </span>
          )}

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
            disabled={loading || !statusLoaded}
            className="neu-coral mt-1 flex h-[44px] w-full cursor-pointer items-center justify-center rounded-full text-[13px] font-bold text-white transition-transform hover:scale-[1.01] active:scale-[0.99] disabled:opacity-60"
          >
            {loading
              ? setupRequired
                ? '正在初始化管理员密码...'
                : '正在验证会话...'
              : setupRequired
                ? '完成初始化并进入调度台'
                : '解锁进入调度台'}
          </button>
        </form>
      </div>
    </div>
  );
};
