import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api, type Perm, type SessionInfo, type User } from "./api";
import { applyTheme, storedPref } from "./theme";

type AuthState = {
  user: User | null;
  perms: Set<string>;
  loading: boolean;
  can: (code: string) => boolean;
  reload: () => Promise<void>;
  signOut: () => Promise<void>;
};

const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [perms, setPerms] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(true);

  const reload = useCallback(async () => {
    try {
      const [me, p] = await Promise.all([
        api<SessionInfo>("GET", "/api/v1/me"),
        api<{ permissions: Perm[] }>("GET", "/api/v1/me/permissions"),
      ]);
      setUser(me.user);
      // The account's saved appearance wins over this device's cached one (support views keep the viewer's own).
      if (me.user.theme && me.user.theme !== storedPref() && !sessionStorage.getItem("sx_va")) applyTheme(me.user.theme);
      setPerms(new Set(p.permissions.map((x) => x.code)));
    } catch {
      setUser(null);
      setPerms(new Set());
    } finally {
      setLoading(false);
    }
  }, []);

  const signOut = useCallback(async () => {
    try {
      await api("POST", "/api/v1/auth/logout");
    } finally {
      setUser(null);
      setPerms(new Set());
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const value = useMemo<AuthState>(
    () => ({ user, perms, loading, can: (c) => perms.has(c), reload, signOut }),
    [user, perms, loading, reload, signOut],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth outside AuthProvider");
  return v;
}

// Where each kind of account lands after signing out or when not signed in.
export function loginPathFor(user: User | null): string {
  if (!user) return "/login";
  if (user.org.type === "platform") return "/admin/login";
  if (user.org.type === "nbfc") return "/nbfc/login";
  return "/login";
}
