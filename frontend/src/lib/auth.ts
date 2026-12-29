// Token + identity storage. Dev-grade: the JWT lives in localStorage and is
// attached to API calls and the WS handshake. (Per comet conventions this is the
// single place auth state is read/written.)
import type { SignIn } from "./api";
import type { Profile, Role } from "./types";

const TOKEN_KEY = "axon.token";
const USER_KEY = "axon.user";

export interface Session {
  token: string;
  userId: string;
  role: Role;
  /** Absent for a development token, which can use the library but not Jarvis. */
  profile?: Profile;
}

export const sessionFrom = ({ token, role, profile }: SignIn): Session => ({
  token,
  role,
  profile,
  userId: profile.id,
});

export function saveSession(s: Session): void {
  if (typeof window === "undefined") return;
  localStorage.setItem(TOKEN_KEY, s.token);
  localStorage.setItem(USER_KEY, JSON.stringify({ userId: s.userId, role: s.role, profile: s.profile }));
}

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(TOKEN_KEY);
}

export function getSession(): Session | null {
  if (typeof window === "undefined") return null;
  const token = localStorage.getItem(TOKEN_KEY);
  const raw = localStorage.getItem(USER_KEY);
  if (!token || !raw) return null;
  try {
    const { userId, role, profile } = JSON.parse(raw);
    return { token, userId, role, profile };
  } catch {
    return null;
  }
}

export function clearSession(): void {
  if (typeof window === "undefined") return;
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
}
