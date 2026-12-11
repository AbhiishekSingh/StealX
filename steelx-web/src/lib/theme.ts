// Appearance: dark, light, or follow the device. The choice is saved on the person's account
// (PUT /api/v1/me/preferences) and cached on this device so pages paint in the right theme
// before anyone signs in. index.html applies the cached value before React starts.
import { useEffect, useState } from "react";

export type ThemePref = "dark" | "light" | "system";
export type Theme = "dark" | "light";

const KEY = "sx_theme";
const EVENT = "sx-theme";
const META: Record<Theme, string> = { dark: "#17181C", light: "#ECE8E1" };

const media = () => (typeof window !== "undefined" && window.matchMedia ? window.matchMedia("(prefers-color-scheme: light)") : null);

export function storedPref(): ThemePref {
  try {
    const v = localStorage.getItem(KEY);
    if (v === "dark" || v === "light" || v === "system") return v;
  } catch { /* storage blocked: fall through */ }
  return "dark";
}

export function resolveTheme(p: ThemePref): Theme {
  return p === "system" ? (media()?.matches ? "light" : "dark") : p;
}

export function currentTheme(): Theme {
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

/** Apply a preference to the page. `animate` cross-fades colours for a moment (skipped for reduced motion). */
export function applyTheme(p: ThemePref, animate = false): void {
  const root = document.documentElement;
  const t = resolveTheme(p);
  if (animate) {
    root.classList.add("theme-anim");
    window.setTimeout(() => root.classList.remove("theme-anim"), 320);
  }
  root.dataset.theme = t;
  root.dataset.themePref = p;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", META[t]);
  try { localStorage.setItem(KEY, p); } catch { /* ignore */ }
  window.dispatchEvent(new CustomEvent(EVENT, { detail: { pref: p, theme: t } }));
}

// When following the device, react to the device switching between light and dark.
media()?.addEventListener?.("change", () => {
  if (storedPref() === "system") applyTheme("system", true);
});

/** The theme actually showing, kept in sync with changes from Settings or the device. */
export function useTheme(): { pref: ThemePref; theme: Theme } {
  const [s, set] = useState(() => ({ pref: storedPref(), theme: currentTheme() }));
  useEffect(() => {
    const on = () => set({ pref: storedPref(), theme: currentTheme() });
    window.addEventListener(EVENT, on);
    return () => window.removeEventListener(EVENT, on);
  }, []);
  return s;
}
