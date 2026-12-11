import { useEffect, useRef, useState, type ClipboardEvent, type KeyboardEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";


export function Brand(_: { tag?: string }) {
  return (
    <Link to="/" className="brand" aria-label="Steel Exchange home">
      <svg width="30" height="30" viewBox="0 0 32 32" aria-hidden="true">
        <rect width="32" height="32" rx="9" style={{ fill: "var(--chalk)" }} />
        {/* I-beam cross-section */}
        <path d="M8 8h16v4h-6v8h6v4H8v-4h6v-8H8z" style={{ fill: "var(--bg)" }} />
      </svg>
      <span className="brand-name">Steel Exchange</span>
    </Link>
  );
}

type Step = { title: string; text: string };

export function AuthLayout(props: {
  tag?: string;
  headline: string;
  lede?: string;
  steps?: Step[];
  children: ReactNode;
  foot?: ReactNode;
}) {
  return (
    <div className="auth">
      <section className="hero">
        <Brand />
        <div className="hero-copy">
          <h1>{props.headline}</h1>
        </div>
      </section>
      <main className="panel">
        <div className="panel-inner">{props.children}</div>
        <div className="panel-foot">{props.foot}</div>
      </main>
    </div>
  );
}

export function Submit({ busy, children, disabled }: { busy: boolean; children: ReactNode; disabled?: boolean }) {
  return (
    <button type="submit" className="btn btn-primary" disabled={busy || disabled} aria-busy={busy}>
      {busy && <span className="spinner" aria-hidden="true" />}
      {children}
    </button>
  );
}

export function ErrorText({ children }: { children?: string | null }) {
  return children ? (
    <p className="error" role="alert">
      {children}
    </p>
  ) : null;
}

export function PasswordInput(props: {
  id: string;
  value: string;
  onChange: (v: string) => void;
  autoComplete: string;
  invalid?: boolean;
  autoFocus?: boolean;
}) {
  const [show, setShow] = useState(false);
  return (
    <div className={"input" + (props.invalid ? " invalid" : "")}>
      <input
        id={props.id}
        type={show ? "text" : "password"}
        value={props.value}
        onChange={(e) => props.onChange(e.target.value)}
        autoComplete={props.autoComplete}
        autoFocus={props.autoFocus}
        required
        maxLength={128}
      />
      <button type="button" className="reveal" onClick={() => setShow(!show)} aria-label={show ? "Hide password" : "Show password"}>
        {show ? "Hide" : "Show"}
      </button>
    </div>
  );
}

/** Six single-digit boxes with auto-advance, backspace and paste support. */
export function OtpInput(props: {
  value: string;
  onChange: (v: string) => void;
  onComplete?: (v: string) => void;
  invalid?: boolean;
  label: string;
}) {
  const refs = useRef<(HTMLInputElement | null)[]>([]);
  const digits = props.value.padEnd(6, " ").slice(0, 6).split("");

  useEffect(() => {
    refs.current[0]?.focus();
  }, []);

  const set = (next: string) => {
    const clean = next.replace(/\D/g, "").slice(0, 6);
    props.onChange(clean);
    if (clean.length === 6) props.onComplete?.(clean);
    refs.current[Math.min(clean.length, 5)]?.focus();
  };

  const onKey = (i: number, e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Backspace") {
      e.preventDefault();
      const v = props.value;
      if (i < v.length) set(v.slice(0, i) + v.slice(i + 1));
      else set(v.slice(0, -1));
    } else if (e.key === "ArrowLeft") refs.current[Math.max(i - 1, 0)]?.focus();
    else if (e.key === "ArrowRight") refs.current[Math.min(i + 1, 5)]?.focus();
  };

  const onPaste = (e: ClipboardEvent<HTMLInputElement>) => {
    e.preventDefault();
    set(e.clipboardData.getData("text"));
  };

  return (
    <div className={"otp" + (props.invalid ? " invalid" : "")} role="group" aria-label={props.label}>
      {digits.map((d, i) => (
        <input
          key={i}
          ref={(el) => (refs.current[i] = el)}
          className={d.trim() ? "filled" : ""}
          inputMode="numeric"
          autoComplete={i === 0 ? "one-time-code" : "off"}
          aria-label={`Digit ${i + 1}`}
          value={d.trim()}
          onKeyDown={(e) => onKey(i, e)}
          onPaste={onPaste}
          onChange={(e) => {
            const typed = e.target.value.replace(/\D/g, "");
            if (!typed) return;
            if (typed.length > 1) return set(typed); // autofill drops the whole code in one box
            const v = props.value.padEnd(i, "").slice(0, i) + typed + props.value.slice(i + 1);
            set(v);
          }}
        />
      ))}
    </div>
  );
}

export function useCountdown(seconds: number, key: unknown) {
  const [left, setLeft] = useState(seconds);
  useEffect(() => {
    setLeft(seconds);
    const t = setInterval(() => setLeft((l) => (l > 0 ? l - 1 : 0)), 1000);
    return () => clearInterval(t);
  }, [seconds, key]);
  return left;
}
