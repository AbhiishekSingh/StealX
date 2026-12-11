// Settings → Appearance. Saved to the person's account, so it follows them to every device.
import { Check, Monitor, Moon, Sun } from "lucide-react";
import { useState } from "react";

import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { applyTheme, type ThemePref, useTheme } from "../lib/theme";

// Fixed colours on purpose: each preview shows that theme, whichever one is active now (Option F mono).
const PREVIEW: Record<"dark" | "light", { bg: string; side: string; card: string; line: string; ink: string; soft: string; accent: string }> = {
  dark: { bg: "#09090a", side: "#17171a", card: "#1b1b1e", line: "#2c2c30", ink: "#f4f4f5", soft: "#6b6b72", accent: "#6fd394" },
  light: { bg: "#e9e9ea", side: "#f4f4f5", card: "#ffffff", line: "#d9d9dd", ink: "#111113", soft: "#a9a9b0", accent: "#1d7744" },
};

function Mini({ t }: { t: "dark" | "light" }) {
  const c = PREVIEW[t];
  return (
    <svg viewBox="0 0 120 72" aria-hidden="true">
      <rect width="120" height="72" fill={c.bg} />
      <rect width="28" height="72" fill={c.side} />
      <rect x="5" y="7" width="12" height="4" rx="2" fill={c.accent} />
      {[18, 26, 34, 42].map((y) => <rect key={y} x="5" y={y} width="17" height="3" rx="1.5" fill={c.soft} />)}
      <rect x="35" y="8" width="38" height="6" rx="2" fill={c.ink} />
      <rect x="35" y="21" width="24" height="18" rx="3" fill={c.card} stroke={c.line} />
      <rect x="63" y="21" width="24" height="18" rx="3" fill={c.card} stroke={c.line} />
      <rect x="91" y="21" width="23" height="18" rx="3" fill={c.card} stroke={c.line} />
      <rect x="39" y="29" width="10" height="5" rx="1" fill={c.ink} />
      <rect x="67" y="29" width="10" height="5" rx="1" fill={c.ink} />
      <rect x="95" y="29" width="10" height="5" rx="1" fill={c.accent} />
      <rect x="35" y="44" width="79" height="22" rx="3" fill={c.card} stroke={c.line} />
      <polyline points="39,60 52,55 64,58 77,50 90,53 110,47" fill="none" stroke={c.accent} strokeWidth="1.6" />
    </svg>
  );
}

const OPTIONS: { v: ThemePref; label: string; Icon: typeof Moon }[] = [
  { v: "dark", label: "Dark", Icon: Moon },
  { v: "light", label: "Light", Icon: Sun },
  { v: "system", label: "Match device", Icon: Monitor },
];

export function Appearance({ compact }: { compact?: boolean }) {
  const { user } = useAuth();
  const { pref } = useTheme();
  const [busy, setBusy] = useState<ThemePref | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const viewing = !!sessionStorage.getItem("sx_va");

  async function choose(v: ThemePref) {
    if (v === pref || busy) return;
    const before = pref;
    setErr(null);
    applyTheme(v, true); // show it straight away, then save
    if (!user || viewing) return; // signed out or support view: this device only
    setBusy(v);
    try {
      await api("PUT", "/api/v1/me/preferences", { theme: v });
    } catch (e) {
      applyTheme(before, true);
      setErr(e instanceof ApiError ? e.message : "Couldn't save your appearance. Try again.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className={"appearance" + (compact ? " compact" : "")}>
      <div className="appearance-opts" role="radiogroup" aria-label="Appearance">
        {OPTIONS.map(({ v, label, Icon }) => {
          const on = pref === v;
          return (
            <button key={v} type="button" role="radio" aria-checked={on} className={"appearance-opt" + (on ? " on" : "")} onClick={() => void choose(v)}>
              <span className="appearance-prev">
                {v === "system" ? <span className="split"><Mini t="light" /><Mini t="dark" /></span> : <Mini t={v} />}
              </span>
              <span className="appearance-label">
                <Icon size={15} /> {label}
                {on && <span className="appearance-check"><Check size={13} /></span>}
              </span>
            </button>
          );
        })}
      </div>
      {err && <p className="appearance-note"><span className="error">{err}</span></p>}
    </div>
  );
}
