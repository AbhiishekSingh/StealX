// A bar of steel taking on its temper colours, drawn once as the page loads.
// The colours are the real oxide tints steel shows between ~220 °C and ~320 °C.
export function TemperBar() {
  return (
    <div className="temper" aria-hidden="true">
      <svg viewBox="0 0 1200 150" preserveAspectRatio="none">
        <defs>
          <linearGradient id="tint" x1="0" x2="1" y1="0" y2="0">
            <stop offset="0" stopColor="#c9c5bc" />
            <stop offset=".12" stopColor="#e8d49a" />
            <stop offset=".26" stopColor="#d4a24a" />
            <stop offset=".40" stopColor="#a5642f" />
            <stop offset=".54" stopColor="#7a3d66" />
            <stop offset=".67" stopColor="#3f3f8f" />
            <stop offset=".82" stopColor="#5b86b8" />
            <stop offset="1" stopColor="#8d979f" />
          </linearGradient>
          <linearGradient id="cold" x1="0" x2="1">
            <stop offset="0" stopColor="#5d6168" />
            <stop offset="1" stopColor="#474a50" />
          </linearGradient>
          {/* top bevel highlight and underside shadow give the bar thickness */}
          <linearGradient id="bevel" x1="0" x2="0" y1="0" y2="1">
            <stop offset="0" stopColor="#fff" stopOpacity=".55" />
            <stop offset=".08" stopColor="#fff" stopOpacity=".12" />
            <stop offset=".5" stopColor="#fff" stopOpacity="0" />
            <stop offset=".86" stopColor="#000" stopOpacity=".18" />
            <stop offset="1" stopColor="#000" stopOpacity=".5" />
          </linearGradient>
          {/* brushed, rolling-direction grain */}
          <filter id="grain" x="0" y="0" width="100%" height="100%">
            <feTurbulence type="fractalNoise" baseFrequency="0.0015 0.9" numOctaves="2" seed="7" />
            <feColorMatrix values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 .5 0" />
          </filter>
          {/* soft leading edge for the heat as it travels along the bar */}
          <linearGradient id="front" x1="0" x2="1">
            <stop offset="0" stopColor="#fff" />
            <stop offset=".88" stopColor="#fff" />
            <stop offset="1" stopColor="#000" />
          </linearGradient>
          <mask id="heatMask" maskUnits="userSpaceOnUse" x="0" y="0" width="1200" height="150">
            <rect className="temper-front" x="-1400" y="0" width="1400" height="150" fill="url(#front)" />
          </mask>
          <clipPath id="barShape">
            <rect x="0" y="28" width="1200" height="94" rx="6" />
          </clipPath>
          <linearGradient id="sheen" x1="0" x2="1">
            <stop offset="0" stopColor="#fff" stopOpacity="0" />
            <stop offset=".5" stopColor="#fff" stopOpacity=".35" />
            <stop offset="1" stopColor="#fff" stopOpacity="0" />
          </linearGradient>
        </defs>

        <ellipse cx="600" cy="132" rx="620" ry="10" fill="#000" opacity=".45" />

        <g clipPath="url(#barShape)">
          <rect x="0" y="28" width="1200" height="94" fill="url(#cold)" />
          <rect x="0" y="28" width="1200" height="94" fill="url(#tint)" mask="url(#heatMask)" />
          <rect x="0" y="28" width="1200" height="94" filter="url(#grain)" opacity=".4" />
          <rect x="0" y="28" width="1200" height="94" fill="url(#bevel)" />
          <rect className="temper-sheen" x="-300" y="28" width="260" height="94" fill="url(#sheen)" />
        </g>
      </svg>
      <div className="temper-scale">
        <span>220 °C</span>
        <span>240</span>
        <span>255</span>
        <span>270</span>
        <span>290</span>
        <span>320 °C</span>
      </div>
      <style>{`
        .temper-front { animation: heat 2.6s cubic-bezier(.55,.05,.3,1) .25s forwards; }
        .temper-sheen { animation: sheen 1.6s ease-out 2.5s forwards; }
        @keyframes heat { to { transform: translateX(1400px); } }
        @keyframes sheen { to { transform: translateX(1600px); } }
        @media (prefers-reduced-motion: reduce) {
          .temper-front { animation: none; transform: translateX(1400px); }
          .temper-sheen { display: none; }
        }
      `}</style>
    </div>
  );
}
