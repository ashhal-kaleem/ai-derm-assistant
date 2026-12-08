import { SUPABASE_ANON_KEY, SUPABASE_URL } from "@/config";

const SESSION_KEY = "dermassist.supabase_session.v1";
export const AUTH_CHANGE_EVENT = "dermassist-auth-change";

export function isAuthConfigured() {
  return Boolean(SUPABASE_URL && SUPABASE_ANON_KEY);
}

function notifyAuthChange() {
  window.dispatchEvent(new Event(AUTH_CHANGE_EVENT));
}

export function loadSession() {
  try {
    const raw = localStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed?.access_token ? parsed : null;
  } catch {
    return null;
  }
}

function saveSession(session) {
  try {
    if (session) {
      localStorage.setItem(SESSION_KEY, JSON.stringify(session));
    } else {
      localStorage.removeItem(SESSION_KEY);
    }
  } catch {
    // ignore storage errors
  }
  notifyAuthChange();
}

function normalizeSession(data) {
  if (!data?.access_token) return null;
  const expiresAt = data.expires_at
    ? Number(data.expires_at) * 1000
    : Date.now() + Number(data.expires_in || 3600) * 1000;
  return {
    access_token: data.access_token,
    refresh_token: data.refresh_token || null,
    expires_at: expiresAt,
    user: data.user ? { id: data.user.id, email: data.user.email } : null,
  };
}

async function authFetch(path, body, token = null) {
  if (!isAuthConfigured()) {
    throw new Error("Supabase authentication is not configured in this frontend.");
  }
  const headers = {
    apikey: SUPABASE_ANON_KEY,
    "Content-Type": "application/json",
  };
  if (token) headers.Authorization = `Bearer ${token}`;

  const res = await fetch(`${SUPABASE_URL}/auth/v1${path}`, {
    method: "POST",
    headers,
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.msg || data.error_description || data.error || `Auth failed (HTTP ${res.status})`);
  }
  return data;
}

export async function signIn(email, password) {
  const data = await authFetch("/token?grant_type=password", { email, password });
  const session = normalizeSession(data);
  if (!session) throw new Error("Sign in did not return an access token.");
  saveSession(session);
  return session;
}

export async function signUp(email, password) {
  const data = await authFetch("/signup", { email, password });
  const session = normalizeSession(data);
  if (session) {
    saveSession(session);
    return { session, needsConfirmation: false };
  }
  return { session: null, needsConfirmation: true };
}

export async function signOut() {
  const current = loadSession();
  saveSession(null);
  if (current?.access_token && isAuthConfigured()) {
    await authFetch("/logout", null, current.access_token).catch(() => {});
  }
}

export async function getAccessToken() {
  const session = loadSession();
  if (!session) return null;
  if (!session.expires_at || session.expires_at - Date.now() > 60_000) {
    return session.access_token;
  }
  if (!session.refresh_token || !isAuthConfigured()) {
    saveSession(null);
    return null;
  }
  try {
    const data = await authFetch("/token?grant_type=refresh_token", {
      refresh_token: session.refresh_token,
    });
    const refreshed = normalizeSession(data);
    if (!refreshed) {
      saveSession(null);
      return null;
    }
    saveSession(refreshed);
    return refreshed.access_token;
  } catch {
    saveSession(null);
    return null;
  }
}
