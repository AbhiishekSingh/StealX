// Thin fetch wrapper for the Steel Exchange API.
// - Cookies carry the session (httpOnly); we never touch tokens in JS.
// - State-changing calls send the CSRF double-submit header.
// - A 401 triggers one silent refresh, then the call is retried.

export type ApiErrorBody = { code: string; message: string; [k: string]: unknown };

export class ApiError extends Error {
  status: number;
  body: ApiErrorBody;
  constructor(status: number, body: ApiErrorBody) {
    super(body.message);
    this.status = status;
    this.body = body;
  }
}

function cookie(name: string): string {
  const m = document.cookie.match(new RegExp("(?:^|; )" + name + "=([^;]*)"));
  return m ? decodeURIComponent(m[1]) : "";
}

// During a support view ("view as user") this tab carries a short-lived, read-only token
// instead of the admin's own cookies. It lives only in this tab's sessionStorage.
export function supportView(): { token: string; sid: string; exp: string; user: { name: string; org: string } } | null {
  try {
    const v = sessionStorage.getItem("sx_va");
    return v ? JSON.parse(v) : null;
  } catch {
    return null;
  }
}

async function raw(method: string, path: string, body?: unknown): Promise<Response> {
  const headers: Record<string, string> = { "X-Client": "web" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const va = supportView();
  if (va) {
    headers["Authorization"] = `Bearer ${va.token}`;
    return fetch(path, { method, headers, credentials: "omit", body: body === undefined ? undefined : JSON.stringify(body) });
  }
  if (method !== "GET") headers["X-CSRF-Token"] = cookie("sx_csrf");
  return fetch(path, {
    method,
    headers,
    credentials: "same-origin",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

let refreshing: Promise<boolean> | null = null;

async function tryRefresh(): Promise<boolean> {
  if (!cookie("sx_csrf")) return false;
  refreshing ??= raw("POST", "/api/v1/auth/refresh")
    .then((r) => r.ok)
    .catch(() => false)
    .finally(() => setTimeout(() => (refreshing = null), 0));
  return refreshing;
}

async function parse<T>(r: Response): Promise<T> {
  const data = r.status === 204 ? null : await r.json().catch(() => null);
  if (!r.ok) {
    const detail = (data && (data as { detail?: unknown }).detail) as ApiErrorBody | undefined;
    throw new ApiError(
      r.status,
      detail && typeof detail === "object" && "message" in detail
        ? detail
        : { code: "network", message: "Something went wrong on our side. Try again in a moment." },
    );
  }
  return data as T;
}

const NO_REFRESH = ["/api/v1/auth/otp", "/api/v1/auth/password", "/api/v1/auth/mfa", "/api/v1/auth/invite", "/api/v1/auth/refresh"];

export async function api<T>(method: string, path: string, body?: unknown): Promise<T> {
  let r: Response;
  try {
    r = await raw(method, path, body);
  } catch {
    throw new ApiError(0, { code: "offline", message: "Can't reach Steel Exchange. Check your internet connection." });
  }
  if (r.status === 401 && !supportView() && !NO_REFRESH.some((p) => path.startsWith(p)) && (await tryRefresh())) {
    r = await raw(method, path, body);
  }
  return parse<T>(r);
}

// ---------- types ----------

export type Org = { id: string; name: string; type: "platform" | "stockist" | "buyer" | "nbfc"; status: string };
export type User = {
  id: string;
  full_name: string;
  email: string | null;
  phone: string | null;
  login_method: "otp" | "password_mfa";
  theme?: "dark" | "light" | "system";
  roles: { code: string; name: string }[];
  org: Org;
};
export type SessionInfo = { user: User; session: { id: string; idle_expires_at: string; absolute_expires_at: string } };
export type Perm = { code: string; scope: string };

/** Multipart upload (dispatch photos, dispute evidence). Same CSRF and refresh rules as api(). */
export async function upload<T>(path: string, form: FormData): Promise<T> {
  const send = () => fetch(path, { method: "POST", credentials: "same-origin", body: form, headers: { "X-Client": "web", "X-CSRF-Token": cookie("sx_csrf") } });
  let r: Response;
  try {
    r = await send();
    if (r.status === 401 && (await tryRefresh())) r = await send();
  } catch {
    throw new ApiError(0, { code: "offline", message: "Can't reach Steel Exchange. Check your internet connection." });
  }
  return parse<T>(r);
}
