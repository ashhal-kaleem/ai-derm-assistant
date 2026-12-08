import React, { useState } from "react";
import { Lock, Loader2, Mail } from "lucide-react";
import { SpotlightCard } from "@/components/ui/spotlight-card";
import { isAuthConfigured, signIn, signUp } from "@/lib/auth";

export default function AuthCard({
  title = "Sign in to access your history",
  subtitle = "Your saved lesion scans and timelines are private to your account.",
  onAuthenticated,
  addToast,
}) {
  const [mode, setMode] = useState("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState(null);

  const configured = isAuthConfigured();

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!email.trim() || !password) return;
    setBusy(true);
    setNotice(null);
    try {
      if (mode === "signin") {
        const session = await signIn(email.trim(), password);
        addToast?.({ type: "success", title: "Signed in", message: `Welcome back, ${session.user?.email || email.trim()}.` });
        onAuthenticated?.(session);
      } else {
        const res = await signUp(email.trim(), password);
        if (res.needsConfirmation) {
          setNotice("Account created. Check your email to confirm your address, then sign in.");
          setMode("signin");
        } else {
          addToast?.({ type: "success", title: "Account created", message: "Your private history is ready." });
          onAuthenticated?.(res.session);
        }
      }
    } catch (err) {
      setNotice(err.message || "Authentication failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <SpotlightCard className="p-6 max-w-md mx-auto">
      <div className="flex items-center gap-2 mb-1">
        <Lock className="w-4 h-4 text-emerald-700" />
        <h3 className="font-heading font-bold text-base text-slate-900">{title}</h3>
      </div>
      <p className="text-xs text-slate-500 mb-4">{subtitle}</p>

      {!configured ? (
        <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-xl p-3">
          Authentication is not configured yet (set <code>VITE_SUPABASE_URL</code> and{" "}
          <code>VITE_SUPABASE_ANON_KEY</code>).
        </p>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-3">
          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1" htmlFor="auth-email">
              Email
            </label>
            <div className="relative">
              <Mail className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                id="auth-email"
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                className="w-full rounded-xl border border-emerald-200 bg-white pl-9 pr-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1" htmlFor="auth-password">
              Password
            </label>
            <input
              id="auth-password"
              type="password"
              required
              minLength={6}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="At least 6 characters"
              className="w-full rounded-xl border border-emerald-200 bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
            />
          </div>

          {notice && <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-xl p-2.5">{notice}</p>}

          <button
            type="submit"
            disabled={busy}
            className="w-full flex items-center justify-center gap-2 px-4 py-2.5 rounded-2xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold transition-colors disabled:opacity-50"
          >
            {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : null}
            {mode === "signin" ? "Sign in" : "Create account"}
          </button>

          <p className="text-center text-xs text-slate-500">
            {mode === "signin" ? "New here?" : "Already have an account?"}{" "}
            <button
              type="button"
              onClick={() => {
                setMode(mode === "signin" ? "signup" : "signin");
                setNotice(null);
              }}
              className="font-semibold text-emerald-700 hover:underline"
            >
              {mode === "signin" ? "Create an account" : "Sign in"}
            </button>
          </p>
        </form>
      )}
    </SpotlightCard>
  );
}
