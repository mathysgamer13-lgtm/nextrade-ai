import { useEffect, useRef, type ReactNode } from "react";
import { moving } from "./motion";

/** Scènes d'en-tête : une par écran. Toutes dessinent de vraies données, ou l'action en cours ; aucune valeur n'est inventée. */
export const RGB = { gain: "116 226 180", perte: "255 130 113", gris: "167 159 153", clair: "246 241 235", or: "240 201 135", lilas: "196 180 239", rose: "242 198 207" };
const NACRE = ["#b9ecd9", "#f3e6cf", "#f2c6cf", "#cdbff2"];
type G = CanvasRenderingContext2D;
interface Frame { g: G; w: number; h: number; t: number; age: number; dt: number; ptr: { x: number; y: number; on: boolean } }
const out = (x: number) => 1 - (1 - Math.min(1, Math.max(0, x))) ** 4;
function nacre(g: G, x0: number, y0: number, x1: number, y1: number) { const l = g.createLinearGradient(x0, y0, x1, y1); NACRE.forEach((c, i) => l.addColorStop(i / 3, c)); return l; }

/** Zone de dessin : densité de l'écran, pause hors de vue, une seule image si les animations sont coupées. */
export function Scene({ draw, label, className = "absolute inset-0 size-full", touch }: { draw: (f: Frame) => void; label?: string; className?: string; touch?: boolean }) {
  const cv = useRef<HTMLCanvasElement>(null), fn = useRef(draw), still = useRef<(() => void) | null>(null);
  fn.current = draw;
  useEffect(() => { still.current?.(); });
  useEffect(() => {
    const c = cv.current!, g = c.getContext("2d")!, dpr = Math.min(2, devicePixelRatio || 1), ptr = { x: 0, y: 0, on: false };
    let w = 0, h = 0, raf = 0, seen = true, born = 0, last = 0;
    const paint = (t: number, age: number, dt: number) => { if (!w) return; g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h); fn.current({ g, w, h, t, age, dt, ptr }); };
    const anim = moving();
    if (!anim) still.current = () => paint(4000, 1e6, 0.016);
    const ro = new ResizeObserver(([e]) => { w = e.contentRect.width; h = e.contentRect.height; c.width = w * dpr; c.height = h * dpr; if (!anim) still.current!(); });
    ro.observe(c);
    const frame = (t: number) => { born ||= t; paint(t, t - born, Math.min(0.05, (t - last) / 1000)); last = t; raf = requestAnimationFrame(frame); };
    const run = () => { cancelAnimationFrame(raf); if (anim && seen && !document.hidden) raf = requestAnimationFrame(frame); };
    const io = new IntersectionObserver(([e]) => { seen = e.isIntersecting; run(); });
    io.observe(c); document.addEventListener("visibilitychange", run);
    const move = (e: PointerEvent) => { const o = c.getBoundingClientRect(); ptr.x = e.clientX - o.left; ptr.y = e.clientY - o.top; ptr.on = true; }, off = () => { ptr.on = false; };
    if (touch) { c.addEventListener("pointermove", move); c.addEventListener("pointerdown", move); c.addEventListener("pointerleave", off); }
    return () => { cancelAnimationFrame(raf); ro.disconnect(); io.disconnect(); document.removeEventListener("visibilitychange", run); };
  }, []);
  return <canvas ref={cv} role={label ? "img" : undefined} aria-label={label} aria-hidden={!label} className={className + (touch ? " touch-pan-y" : "")} />;
}

/** Marchés. Une lame par actif : vers le haut s'il monte, vers le bas s'il baisse. Elles s'écartent sous le doigt. */
export function Maree({ items }: { items: { s: string; v: number }[] }) {
  const top = Math.max(0.01, ...items.map((i) => Math.abs(i.v)));
  return <Scene touch label={`Variations de ${items.length} actifs`} draw={({ g, w, h, t, age, ptr }) => {
    const n = items.length, step = (w - 24) / Math.max(1, n), mid = h * 0.47;
    let near = -1, best = 30;
    if (ptr.on) items.forEach((_, i) => { const d = Math.abs(12 + step * (i + 0.5) - ptr.x); if (d < best) { best = d; near = i; } });
    items.forEach((it, i) => {
      const p = out((age - i * 16) / 1100), x0 = 12 + step * (i + 0.5), push = ptr.on ? Math.sign(x0 - ptr.x) * Math.max(0, 1 - Math.abs(x0 - ptr.x) / 70) * 9 : 0, x = x0 + push;
      const len = (6 + Math.sqrt(Math.abs(it.v) / top) * h * 0.34) * p + Math.sin(t / 900 + i * 0.38) * 3, y = mid - Math.sign(it.v || 1) * len, c = it.v >= 0 ? RGB.gain : RGB.perte;
      const l = g.createLinearGradient(0, mid, 0, y); l.addColorStop(0, `rgb(${c} / .05)`); l.addColorStop(1, `rgb(${c} / ${i === near ? 1 : 0.85})`);
      g.strokeStyle = l; g.lineWidth = Math.min(7, step * 0.5) * (i === near ? 1.6 : 1); g.lineCap = "round"; g.beginPath(); g.moveTo(x, mid); g.lineTo(x, y); g.stroke();
      if (i === near) { g.fillStyle = `rgb(${c})`; g.font = "600 13px 'Hanken Grotesk', sans-serif"; g.textAlign = x < 60 ? "left" : x > w - 60 ? "right" : "center"; g.fillText(`${it.s.replace("USDT", "")} ${(it.v * 100).toFixed(1).replace(".", ",")} %`, x, it.v >= 0 ? y - 9 : y + 19); }
    });
  }} />;
}

/** En direct. Chaque analyse reçue est une secousse, de la hauteur de son score. */
export function Sismo({ marks, busy }: { marks: { k: string | number; v: number; c: string }[]; busy: boolean }) {
  const born = useRef(new Map<string | number, number>()), shift = useRef(0);
  return <Scene label="Scores des dernières analyses" draw={({ g, w, h, t, age, dt }) => {
    const gap = 30, base = h * 0.6, live = marks.slice(-Math.ceil(w / gap) - 2);
    let fresh = 0;
    live.forEach((m) => { if (!born.current.has(m.k)) { born.current.set(m.k, age < 900 ? t - 400 + (live.indexOf(m) / live.length) * 900 : t); if (age > 900) fresh++; } });
    shift.current = Math.max(0, shift.current + fresh * gap - dt * Math.max(60, shift.current * 4));
    const pts: [number, number][] = [[0, base]];
    live.forEach((m, i) => {
      const x = w - 26 - (live.length - 1 - i) * gap + shift.current, p = out((t - born.current.get(m.k)!) / 700), H = (m.v / 100) * h * 0.52 * p;
      pts.push([x - 11, base], [x - 6, base + H * 0.16], [x, base - H], [x + 5, base + H * 0.28], [x + 10, base]);
      const l = g.createLinearGradient(0, base - H, 0, base); l.addColorStop(0, `rgb(${m.c} / .30)`); l.addColorStop(1, `rgb(${m.c} / 0)`);
      g.fillStyle = l; g.beginPath(); g.moveTo(x - 7, base); g.lineTo(x, base - H); g.lineTo(x + 6, base); g.fill();
      g.fillStyle = `rgb(${m.c} / ${p})`; g.beginPath(); g.arc(x, base - H, 2.6, 0, 7); g.fill();
    });
    pts.push([w, base]);
    g.strokeStyle = nacre(g, 0, 0, w, 0); g.lineWidth = 1.6; g.lineJoin = "round"; g.beginPath(); pts.forEach(([x, y], i) => i ? g.lineTo(x, y) : g.moveTo(x, y)); g.stroke();
    const sx = (t / (busy ? 5 : 14)) % (w + 120) - 60, s = g.createRadialGradient(sx, base, 0, sx, base, 46);
    s.addColorStop(0, `rgb(246 241 235 / ${busy ? 0.5 : 0.22})`); s.addColorStop(1, "rgb(246 241 235 / 0)"); g.fillStyle = s; g.fillRect(sx - 46, base - 46, 92, 92);
  }} />;
}

/** Leçons. La balance penche du côté qui pèse le plus : gains à droite, pertes à gauche. Une perle par vente. */
export function Balance({ won, lost, nWon, nLost }: { won: number; lost: number; nWon: number; nLost: number }) {
  const a = useRef({ x: 0, v: 0 });
  return <Scene label={`${nWon} ventes gagnantes, ${nLost} perdantes`} draw={({ g, w, h, t, age, dt }) => {
    const goal = won + lost > 0 ? ((won - lost) / (won + lost)) * 0.3 : 0, s = a.current;
    if (age > 1e5) s.x = goal; else if (age > 350) { s.v += ((goal - s.x) * 26 - s.v * 2.4) * dt; s.x += s.v * dt; }
    const ang = s.x + Math.sin(t / 1700) * 0.012, cx = w * 0.62, cy = h * 0.17, L = Math.min(w * 0.26, 150), pan = h * 0.36, p = out(age / 900);
    g.strokeStyle = nacre(g, cx - L, 0, cx + L, 0); g.lineWidth = 2; g.lineCap = "round";
    g.beginPath(); g.moveTo(cx, cy); g.lineTo(cx, cy + (h * 0.72) * p); g.moveTo(cx - 24 * p, cy + h * 0.72); g.lineTo(cx + 24 * p, cy + h * 0.72); g.stroke();
    const X = Math.cos(ang) * L * p, Y = Math.sin(ang) * L * p;
    g.beginPath(); g.moveTo(cx - X, cy - Y); g.lineTo(cx + X, cy + Y); g.stroke();
    g.fillStyle = "#f3e6cf"; g.beginPath(); g.arc(cx, cy, 4.5, 0, 7); g.fill();
    for (const [side, n, c] of [[-1, nLost, RGB.perte], [1, nWon, RGB.gain]] as const) {
      const x = cx + side * X, y = cy + side * Y, sw = Math.sin(t / 1100 + side) * 1.6 - s.v * 14, R = 30 * p;
      g.strokeStyle = "rgb(167 159 153 / .5)"; g.lineWidth = 1; g.beginPath(); g.moveTo(x, y); g.lineTo(x + sw - R, y + pan); g.moveTo(x, y); g.lineTo(x + sw + R, y + pan); g.stroke();
      g.strokeStyle = `rgb(${c})`; g.lineWidth = 2; g.beginPath(); g.ellipse(x + sw, y + pan, R, 7, 0, 0, Math.PI); g.stroke();
      for (let i = 0; i < Math.min(n, 12); i++) { const row = i < 5 ? 0 : i < 9 ? 1 : 2, k = [5, 4, 3][row], j = i - [0, 5, 9][row], q = out((age - 500 - i * 90) / 600); g.fillStyle = `rgb(${c} / ${q})`; g.beginPath(); g.arc(x + sw + (j - (Math.min(k, n - [0, 5, 9][row]) - 1) / 2) * 10, y + pan - 3 - row * 9 - (1 - q) * 50, 4.4, 0, 7); g.fill(); }
    }
  }} />;
}

/** Collier : une perle par événement, du plus ancien au plus récent. Pleine : vente ou fait accompli. Creuse : achat. */
export function Collier({ beads, label }: { beads: { c: string; full: boolean; r?: number }[]; label: string }) {
  return <Scene touch label={label} draw={({ g, w, h, t, age, ptr }) => {
    const n = Math.min(beads.length, Math.floor((w + 20) / 21)), L = beads.slice(0, n).reverse();
    const y = (x: number) => h * 0.22 + Math.sin(((x + 30) / (w + 60)) * Math.PI) * h * 0.34 + Math.sin(t / 1300 + x / 90) * 4 + (ptr.on ? Math.exp(-(((x - ptr.x) / 60) ** 2)) * 22 : 0);
    const p = out(age / 1400);
    g.strokeStyle = nacre(g, 0, 0, w, 0); g.globalAlpha = 0.55; g.lineWidth = 1.2; g.beginPath(); for (let x = -10; x <= (w + 20) * p; x += 6) x < -5 ? g.moveTo(x, y(x)) : g.lineTo(x, y(x)); g.stroke(); g.globalAlpha = 1;
    L.forEach((b, i) => {
      const to = w - 18 - (n - 1 - i) * 21, q = out((age - 200 - (n - i) * 40) / 1100), x = -20 + (to + 20) * q, Y = y(x), r = b.r ?? 6.5;
      if (b.full) { const s = g.createRadialGradient(x - r * 0.35, Y - r * 0.4, 0.5, x, Y, r); s.addColorStop(0, "#fff"); s.addColorStop(0.35, `rgb(${b.c})`); s.addColorStop(1, `rgb(${b.c} / .45)`); g.fillStyle = s; g.beginPath(); g.arc(x, Y, r, 0, 7); g.fill(); }
      else { g.fillStyle = "#080707"; g.strokeStyle = `rgb(${b.c})`; g.lineWidth = 1.8; g.beginPath(); g.arc(x, Y, r - 1, 0, 7); g.fill(); g.stroke(); }
    });
  }} />;
}

/** Brain. Les états du marché coulent en strates ; leur épaisseur est la part des actifs dans chaque état. */
export function Strates({ parts }: { parts: { v: number; c: string }[] }) {
  const sum = parts.reduce((a, p) => a + p.v, 0) || 1;
  return <Scene label="Répartition des actifs par état de marché" draw={({ g, w, h, t, age }) => {
    let acc = 0; const p = out(age / 1600), H = h * 0.62, y0 = h * 0.1;
    const edge = (f: number, x: number, i: number) => y0 + H * f * p + Math.sin(x / 70 + t / 1500 + i * 1.7) * 7 * p + Math.sin(x / 31 - t / 1100 + i) * 3 * p;
    parts.forEach((s, i) => {
      const a = acc / sum; acc += s.v; const b = acc / sum;
      if (!s.v) return;
      const l = g.createLinearGradient(0, 0, w, 0); l.addColorStop(0, `rgb(${s.c} / .12)`); l.addColorStop(0.5, `rgb(${s.c} / .62)`); l.addColorStop(1, `rgb(${s.c} / .28)`);
      g.fillStyle = l; g.beginPath(); for (let x = 0; x <= w + 8; x += 8) x ? g.lineTo(x, edge(a, x, i)) : g.moveTo(x, edge(a, x, i)); for (let x = w + 8; x >= 0; x -= 8) g.lineTo(x, edge(b, x, i + 1) - 2); g.fill();
    });
  }} />;
}

/** Serveur. Un battement par cycle du moteur, de la hauteur du nombre d'actifs analysés. */
export function Pouls({ runs }: { runs: { v: number; ok: boolean }[] }) {
  const top = Math.max(1, ...runs.map((r) => r.v));
  return <Scene label={`${runs.length} derniers cycles du moteur`} draw={({ g, w, h, t, age }) => {
    const L = [...runs].reverse(), n = L.length, step = w / Math.max(1, n), base = h * 0.52, head = out(age / 1500) * w, beat = (t / 2600) % 1 * w;
    const pts: [number, number, boolean][] = [[0, base, true]];
    L.forEach((r, i) => { const x = step * (i + 0.5), H = (0.16 + (r.v / top) * 0.84) * h * 0.36, s = Math.min(step / 5, 7); pts.push([x - s * 2, base, r.ok], [x - s, base + H * 0.22, r.ok], [x, base - H, r.ok], [x + s, base + H * 0.5, r.ok], [x + s * 2, base, r.ok]); });
    pts.push([w, base, true]);
    g.lineWidth = 1.8; g.lineJoin = "round";
    for (let i = 1; i < pts.length; i++) { const [x0, y0] = pts[i - 1], [x1, y1, ok] = pts[i]; if (x0 > head) break; const near = Math.max(0, 1 - Math.abs(x1 - beat) / 70); g.strokeStyle = ok ? `rgb(${RGB.clair} / ${0.28 + near * 0.72})` : `rgb(${RGB.perte} / ${0.6 + near * 0.4})`; g.beginPath(); g.moveTo(x0, y0); g.lineTo(x1, y1); g.stroke(); }
    const i = pts.findIndex((p) => p[0] > beat), [x0, y0] = pts[Math.max(0, i - 1)], [x1, y1] = pts[Math.max(1, i)], y = y0 + (y1 - y0) * ((beat - x0) / Math.max(1, x1 - x0));
    if (beat < head) { const s = g.createRadialGradient(beat, y, 0, beat, y, 16); s.addColorStop(0, "#fff"); s.addColorStop(0.2, "rgb(242 198 207 / .9)"); s.addColorStop(1, "rgb(242 198 207 / 0)"); g.fillStyle = s; g.beginPath(); g.arc(beat, y, 16, 0, 7); g.fill(); }
  }} />;
}

/** Cadran gradué. Backtest : il remonte le temps pendant le calcul. Paramètres : il tourne avec le défilement. */
export function Cadran({ spin, follow }: { spin?: boolean; follow?: boolean }) {
  const a = useRef({ x: 0, v: 0 });
  return <Scene draw={({ g, w, h, age, dt }) => {
    const s = a.current, goal = follow ? scrollY / 190 : 0;
    if (follow) s.x += (goal - s.x) * Math.min(1, dt * 7); else { s.v += ((spin ? -5 : -0.06) - s.v) * Math.min(1, dt * 2); s.x += s.v * dt; }
    const R = h * 0.4, cx = w * 0.7, cy = h * 0.45, p = out(age / 1500), N = 96;
    for (let i = 0; i < N * p; i++) {
      const k = (i / N) * Math.PI * 2 + s.x, big = i % 8 === 0, r1 = R * (big ? 0.78 : 0.86), f = 0.5 + 0.5 * Math.cos(k + 0.9);
      g.strokeStyle = NACRE[Math.floor((i / N) * 4) % 4]; g.globalAlpha = (big ? 0.85 : 0.35) * (0.25 + f * 0.75); g.lineWidth = big ? 2 : 1;
      g.beginPath(); g.moveTo(cx + Math.cos(k) * r1, cy + Math.sin(k) * r1); g.lineTo(cx + Math.cos(k) * R, cy + Math.sin(k) * R); g.stroke();
    }
    g.globalAlpha = 0.5; g.strokeStyle = nacre(g, cx - R, 0, cx + R, 0); g.lineWidth = 1; g.beginPath(); g.arc(cx, cy, R * 0.62, s.x * 2.5, s.x * 2.5 + Math.PI * 1.35 * p); g.stroke(); g.globalAlpha = 1;
  }} />;
}

/** Recherche. Champ de points traversé par une onde à chaque lettre tapée. */
export function Trame({ beat }: { beat: string }) {
  const waves = useRef<{ t: number; x: number }[]>([]), was = useRef(beat), last = useRef(0);
  if (was.current !== beat) { was.current = beat; waves.current = [...waves.current.slice(-5), { t: last.current, x: 0.12 + Math.min(0.7, beat.length * 0.05) }]; }
  return <Scene touch draw={({ g, w, h, t, age, ptr }) => {
    last.current = t;
    const s = 17;
    for (let y = s / 2; y < h * 0.92; y += s) for (let x = s / 2; x < w; x += s) {
      let k = 0.17 + 0.08 * Math.sin(x / 60 + y / 40 + t / 1400);
      const i = Math.hypot(x - w * 0.5, y - h) - age * 0.6; k += Math.exp(-((i / 40) ** 2)) * 0.8;
      for (const v of waves.current) { const d = Math.hypot(x - w * v.x, y - h) - (t - v.t) * 0.42; k += Math.exp(-((d / 22) ** 2)) * Math.max(0, 1 - (t - v.t) / 1500); }
      if (ptr.on) k += Math.exp(-(Math.hypot(x - ptr.x, y - ptr.y) ** 2) / 1600) * 0.9;
      g.fillStyle = NACRE[Math.floor((x / w) * 3.99)]; g.globalAlpha = Math.min(1, k); g.beginPath(); g.arc(x, y, 1.3 + Math.min(1, k) * 2.2, 0, 7); g.fill();
    }
    g.globalAlpha = 1;
  }} />;
}

/** Notifications. Une onde par alerte non lue ; calme plat quand tout est lu. */
export function Ondes({ n }: { n: number }) {
  return <Scene draw={({ g, w, h, t, age }) => {
    const cx = w * 0.8, cy = h * 0.34, k = Math.min(6, n), p = out(age / 900);
    for (let i = 0; i < Math.max(3, k + 2); i++) {
      const q = ((t / (k ? 3600 : 9000) + i / Math.max(3, k + 2)) % 1), r = 12 + q * h * 1.1;
      g.strokeStyle = nacre(g, cx - r, cy - r, cx + r, cy + r); g.globalAlpha = (1 - q) * (k ? 0.8 : 0.22) * p; g.lineWidth = 1.5; g.beginPath(); g.arc(cx, cy, r, 0, 7); g.stroke();
    }
    g.globalAlpha = p; g.fillStyle = k ? nacre(g, cx - 10, cy, cx + 10, cy) : "#302c2a"; g.beginPath(); g.arc(cx, cy, 8 + (k ? Math.sin(t / 300) : 0), 0, 7); g.fill(); g.globalAlpha = 1;
  }} />;
}

/** Comptes. Les membres tournent autour du propriétaire. */
export function Cercle({ names }: { names: string[] }) {
  return <Scene label={`${names.length} membre${names.length > 1 ? "s" : ""}`} draw={({ g, w, h, t, age }) => {
    const cx = w * 0.72, cy = h * 0.42, p = out(age / 1200), R = h * 0.33;
    g.strokeStyle = "rgb(167 159 153 / .25)"; g.lineWidth = 1; g.beginPath(); g.ellipse(cx, cy, R * 1.6 * p, R * p, 0, 0, 7); g.stroke();
    const dot = (x: number, y: number, r: number, name: string, main: boolean) => { g.fillStyle = main ? nacre(g, x - r, y - r, x + r, y + r) : "#211e1d"; g.strokeStyle = nacre(g, x - r, y, x + r, y); g.lineWidth = 1.5; g.beginPath(); g.arc(x, y, r, 0, 7); g.fill(); g.stroke(); g.fillStyle = main ? "#080707" : "#f6f1eb"; g.font = `600 ${r * 0.85}px 'Hanken Grotesk', sans-serif`; g.textAlign = "center"; g.textBaseline = "middle"; g.fillText((name[0] ?? "?").toUpperCase(), x, y + 1); };
    const others = names.slice(1, 13);
    if (!others.length) for (let i = 0; i < 5; i++) { const a = t / 6000 + (i / 5) * Math.PI * 2; g.setLineDash([3, 4]); g.strokeStyle = "rgb(167 159 153 / .5)"; g.beginPath(); g.arc(cx + Math.cos(a) * R * 1.6 * p, cy + Math.sin(a) * R * p, 9 * p, 0, 7); g.stroke(); g.setLineDash([]); }
    others.forEach((m, i) => { const a = t / 6000 + (i / others.length) * Math.PI * 2; dot(cx + Math.cos(a) * R * 1.6 * p, cy + Math.sin(a) * R * p, 14, m, false); });
    dot(cx, cy, 22 * p, names[0] ?? "", true);
  }} />;
}

/** Ordre exécuté : éclat unique, puis une coche nacrée. */
export function Eclat() {
  const bits = useRef(Array.from({ length: 44 }, (_, i) => ({ a: (i / 44) * Math.PI * 2 + Math.random() * 0.2, v: 0.5 + Math.random() * 0.9, r: 1 + Math.random() * 2.6, c: NACRE[i % 4] })));
  return <Scene className="block h-52 w-full" draw={({ g, w, h, age }) => {
    const cx = w / 2, cy = h / 2, p = out(age / 1300), R = 40;
    for (const b of bits.current) { const d = R + p * b.v * h * 0.75; g.globalAlpha = Math.max(0, 1 - age / 1500); g.fillStyle = b.c; g.beginPath(); g.arc(cx + Math.cos(b.a) * d * 1.3, cy + Math.sin(b.a) * d, b.r, 0, 7); g.fill(); }
    g.globalAlpha = 1; g.strokeStyle = nacre(g, cx - R, cy - R, cx + R, cy + R); g.lineCap = "round"; g.lineJoin = "round"; g.lineWidth = 3; g.beginPath(); g.arc(cx, cy, R, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * out(age / 900)); g.stroke();
    const q = out((age - 450) / 600) * 2, P = [[-15, 1], [-4, 12], [17, -12]].map(([x, y]) => [cx + x, cy + y]);
    if (q > 0) { g.lineWidth = 4; g.beginPath(); g.moveTo(P[0][0], P[0][1]); const a = Math.min(1, q), b = Math.max(0, q - 1); g.lineTo(P[0][0] + (P[1][0] - P[0][0]) * a, P[0][1] + (P[1][1] - P[0][1]) * a); if (b) g.lineTo(P[1][0] + (P[2][0] - P[1][0]) * b, P[1][1] + (P[2][1] - P[1][1]) * b); g.stroke(); }
  }} />;
}

/** Principe de chaque stratégie, en un trait : où elle achète et où elle revend. Schéma, sans valeurs. */
const PLAN: Record<string, { d: string; ref?: string; a: [number, number]; b: [number, number] }> = {
  trend: { d: "M4 58 L22 50 L34 54 L52 38 L64 42 L84 24 L96 28 L120 10", ref: "M4 66 C40 60 80 44 120 28", a: [34, 54], b: [120, 10] },
  momentum: { d: "M4 54 C30 54 44 52 58 44 S84 10 96 10 S112 14 120 22", a: [62, 41], b: [108, 13] },
  reversion: { d: "M4 26 C18 22 26 30 38 46 S56 64 66 58 S88 30 120 30", ref: "M4 30 L120 30", a: [58, 60], b: [98, 31] },
  breakout: { d: "M4 46 L16 34 L26 46 L38 33 L50 45 L62 34 L72 44 L86 18 L96 24 L120 6", ref: "M4 30 L120 30", a: [80, 29], b: [120, 6] },
  ma_cross: { d: "M4 60 C40 64 70 44 120 8", ref: "M4 44 C40 52 80 42 120 30", a: [61, 45], b: [120, 8] },
};
export function Principe({ k }: { k: string }) {
  const p = PLAN[k];
  return p ? (
    <svg viewBox="0 0 126 72" preserveAspectRatio="xMinYMid meet" className="h-20 w-full max-w-56" aria-hidden>
      <defs><linearGradient id={"n" + k}>{NACRE.map((c, i) => <stop key={c} offset={i / 3} stopColor={c} />)}</linearGradient></defs>
      {p.ref && <path d={p.ref} fill="none" stroke="#a79f99" strokeOpacity=".45" strokeWidth="1.2" strokeDasharray="3 4" />}
      <path d={p.d} pathLength={1} className="dessin" fill="none" stroke={`url(#n${k})`} strokeWidth="2.4" strokeLinejoin="round" strokeLinecap="round" />
      {([[p.a, "#74e2b4"], [p.b, "#f6f1eb"]] as const).map(([c, f]) => <g key={f}><circle cx={c[0]} cy={c[1]} r="3.6" fill={f} />{moving() && <circle cx={c[0]} cy={c[1]} r="3.6" fill="none" stroke={f}><animate attributeName="r" values="3.6;11" dur="2.2s" repeatCount="indefinite" /><animate attributeName="opacity" values=".8;0" dur="2.2s" repeatCount="indefinite" /></circle>}</g>)}
    </svg>) : null;
}

export interface Ring { label: string; value: number; text: string }
/** Risques. Trois anneaux : plus ils se ferment, plus la limite est proche. */
export function Anneaux({ rings }: { rings: Ring[] }): ReactNode {
  return (
    <svg viewBox="0 0 200 200" className="size-52 -rotate-90" role="img" aria-label={rings.map((r) => `${r.label} ${r.text}`).join(", ")}>
      <defs><linearGradient id="an">{NACRE.map((c, i) => <stop key={c} offset={i / 3} stopColor={c} />)}</linearGradient></defs>
      {rings.map((r, i) => { const R = 90 - i * 22, v = Math.min(1, Math.max(0.004, r.value)), C = 2 * Math.PI * R; return <g key={r.label}><circle cx="100" cy="100" r={R} fill="none" stroke="#211e1d" strokeWidth="15" /><circle cx="100" cy="100" r={R} fill="none" stroke={v > 0.9 ? "#ff8271" : v > 0.7 ? "#f0c987" : "url(#an)"} strokeWidth="15" strokeLinecap="round" strokeDasharray={`${C * v} ${C}`}>{moving() && <animate attributeName="stroke-dasharray" values={`0 ${C};0 ${C};${C * v} ${C}`} dur={`${1.3 + i * 0.25}s`} calcMode="spline" keySplines="0 0 1 1;.2 .9 .25 1" keyTimes="0;.12;1" />}</circle></g>; })}
    </svg>);
}

/** Courtier. Serrure à anneaux : chacun s'aligne et se fige quand sa condition est remplie ; les autres cherchent encore. */
export function Serrure({ rings, hot }: { rings: boolean[]; hot?: boolean }) {
  const a = useRef<number[]>([]);
  return <Scene label={`${rings.filter(Boolean).length} verrous ouverts sur ${rings.length}`} draw={({ g, w, h, age, t, dt }) => {
    const cx = w * 0.72, cy = h * 0.46, R = Math.min(h * 0.42, w * 0.34), p = out(age / 1400), all = rings.length > 0 && rings.every(Boolean);
    const ink = (hot ? ["#ff8271", "#f0c987", "#f2c6cf", "#ff8271"] : NACRE);
    rings.forEach((ok, i) => {
      a.current[i] ??= 2 + i * 1.7;
      const x = a.current[i], dir = i % 2 ? -1 : 1;
      a.current[i] = ok ? x - Math.atan2(Math.sin(x), Math.cos(x)) * Math.min(1, dt * 3.5) : x + dir * dt * (0.22 + i * 0.07);
      const r = R * (1 - (i * 0.72) / rings.length), gap = 0.2 + i * 0.035, s = a.current[i] - Math.PI / 2;
      const l = g.createLinearGradient(cx - r, cy - r, cx + r, cy + r); ink.forEach((c, k) => l.addColorStop(k / 3, c));
      g.strokeStyle = l; g.lineCap = "round"; g.globalAlpha = (ok ? 0.95 : 0.3) * p; g.lineWidth = ok ? 5 : 2;
      g.beginPath(); g.arc(cx, cy, r, s + gap, s + gap + (Math.PI * 2 - gap * 2) * p); g.stroke();
      g.lineWidth = 1; g.globalAlpha *= 0.4; for (let k = 0; k < 40; k++) { const q = s + gap + ((Math.PI * 2 - gap * 2) * k) / 39; g.beginPath(); g.moveTo(cx + Math.cos(q) * (r - 5), cy + Math.sin(q) * (r - 5)); g.lineTo(cx + Math.cos(q) * (r - 9), cy + Math.sin(q) * (r - 9)); g.stroke(); }
    });
    // Le passage s'illumine une fois tous les anneaux alignés.
    g.globalAlpha = (all ? 0.75 + 0.25 * Math.sin(t / 600) : 0.16) * p; g.strokeStyle = ink[1]; g.lineWidth = 1.5; g.beginPath(); g.moveTo(cx, cy - R * 1.12); g.lineTo(cx, cy); g.stroke();
    g.beginPath(); g.arc(cx, cy, R * 0.07, 0, 7); g.fillStyle = ink[1]; g.fill(); g.globalAlpha = 1;
  }} />;
}
