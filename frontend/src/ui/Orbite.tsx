import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { STRATS, eur, pct } from "../lib/format";
import { useActs, useOnAct } from "../lib/live";
import type { Act, Position } from "../lib/types";
import { moving } from "./motion";
import { Perle } from "./Perle";

/** Le portefeuille vu comme un système : l'IA au centre, ses positions autour.
 *  Taille d'une bulle : sa part du capital. Couleur : gain ou perte. Trait lumineux : l'actif que le moteur vient réellement d'analyser. */
interface Ball { x: number; y: number; vx: number; vy: number; r: number; hold: boolean }
interface Ping { a: number; born: number; label: string; color: string; hit?: string }
const GREEN = [116, 226, 180], RED = [255, 130, 113], GREY = [167, 159, 153];
const short = (s: string) => s.replace(/(USDT|=X|=F)$/, "").replace(/^\^/, "").replace(/\..*$/, "").slice(0, 7);
const one = (x: number) => { const v = Math.round(x * 1000) / 10; return `${v > 0 ? "+" : ""}${(v || 0).toFixed(1).replace(".", ",")} %`; };
const hash = (s: string) => { let h = 7; for (const c of s) h = (h * 31 + c.charCodeAt(0)) % 9973; return h / 9973; };
/** Teinte continue : neutre à zéro, pleine à ±8 %. */
function tint(p: number) {
  const k = Math.min(1, Math.abs(p) / 0.08) * 0.75 + (Math.abs(p) > 0.0005 ? 0.25 : 0), t = p >= 0 ? GREEN : RED;
  return GREY.map((g, i) => Math.round(g + (t[i] - g) * k)).join(" ");
}

export function Orbite({ positions, cash, equity, ai, running, mood, height = 400 }: { positions: Position[]; cash: number; equity: number; ai: boolean; running: boolean; mood: number; height?: number }) {
  const box = useRef<HTMLDivElement>(null), canvas = useRef<HTMLCanvasElement>(null), nodes = useRef(new Map<string, HTMLButtonElement>());
  const balls = useRef(new Map<string, Ball>()), pings = useRef<Ping[]>([]), queue = useRef<Act[]>([]);
  const [w, setW] = useState(0);
  const nav = useNavigate();
  const acts = useActs();
  const last = acts.at(-1);
  const CORE = 60;

  const radius = useMemo(() => {
    const total = positions.reduce((a, p) => a + Math.max(p.weight, 0.005), 0) || 1;
    const room = Math.max(1, w * height * 0.21);
    return new Map(positions.map((p) => [p.symbol, Math.min(60, Math.max(26, Math.sqrt((room * Math.max(p.weight, 0.005)) / Math.max(total, 0.55) / Math.PI)))]));
  }, [positions, w, height]);
  const live = useRef({ radius, w, ai, running });
  live.current = { radius, w, ai, running };

  useOnAct((a, replay) => {
    if (a.kind === "analysis" && !replay) queue.current.push(a);
    const b = balls.current.get(a.symbol);
    if (b && (a.kind === "buy" || a.kind === "sell" || a.kind === "lesson")) { b.vx += (Math.random() - 0.5) * 6; b.vy -= 4; }
  });
  // À l'ouverture : les dernières analyses déjà reçues, si elles viennent d'avoir lieu.
  useEffect(() => { queue.current.push(...acts.filter((a) => a.kind === "analysis" && Date.now() - +new Date(a.at) < 600_000).slice(-8)); }, [acts.length > 0]);
  useEffect(() => { const o = new ResizeObserver(([e]) => setW(e.contentRect.width)); o.observe(box.current!); return () => o.disconnect(); }, []);

  useEffect(() => {
    if (!w) return;
    const cv = canvas.current!, g = cv.getContext("2d")!, dpr = Math.min(2, devicePixelRatio || 1), cx0 = w / 2, cy0 = height / 2;
    cv.width = w * dpr; cv.height = height * dpr;
    const anim = moving();
    let raf = 0, seen = true, lastPing = 0;

    const step = () => {
      const all = [...balls.current.entries()], n = all.length;
      all.forEach(([k, b], i) => {
        const R = live.current.radius.get(k) ?? b.r;
        b.r += (R - b.r) * 0.12;
        if (b.hold) return;
        const dx = b.x - cx0, dy = b.y - cy0, d = Math.hypot(dx, dy) || 1;
        // Chaque bulle reste près d'une orbite elliptique et y tourne lentement.
        const a = Math.atan2(dy / height, dx / w), ox = cx0 + Math.cos(a) * (w / 2 - b.r - 8) * 0.82, oy = cy0 + Math.sin(a) * (height / 2 - b.r - 6) * 0.82;
        b.vx += (ox - b.x) * 0.004 - (dy / d) * 0.012; b.vy += (oy - b.y) * 0.004 + (dx / d) * 0.012;
        const gap = CORE + b.r + 14 - d;
        if (gap > 0) { b.vx += (dx / d) * gap * 0.05; b.vy += (dy / d) * gap * 0.05; }
        for (let j = i + 1; j < n; j++) {
          const o = all[j][1], ex = o.x - b.x, ey = o.y - b.y, e = Math.hypot(ex, ey) || 1, over = b.r + o.r + 7 - e;
          if (over > 0) { const f = over * 0.045; b.vx -= (ex / e) * f; b.vy -= (ey / e) * f; if (!o.hold) { o.vx += (ex / e) * f; o.vy += (ey / e) * f; } }
        }
      });
      for (const [, b] of all) {
        if (b.hold) continue;
        b.vx *= 0.93; b.vy *= 0.93; b.x += b.vx; b.y += b.vy;
        b.x = Math.min(w - b.r - 4, Math.max(b.r + 4, b.x)); b.y = Math.min(height - b.r - 4, Math.max(b.r + 4, b.y));
      }
    };
    const place = () => { for (const [k, b] of balls.current) { const el = nodes.current.get(k); if (el) { el.style.transform = `translate3d(${b.x - b.r}px,${b.y - b.r}px,0)`; el.style.width = el.style.height = `${b.r * 2}px`; } } };
    const draw = (t: number) => {
      g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, height);
      const { ai, running } = live.current;
      // Fils entre l'IA et les positions qu'elle gère.
      for (const [k, b] of balls.current) {
        const el = nodes.current.get(k);
        g.strokeStyle = el?.dataset.auto ? "rgb(116 226 180 / .22)" : "rgb(167 159 153 / .16)"; g.lineWidth = 1; g.beginPath(); g.moveTo(cx0, cy0); g.lineTo(b.x, b.y); g.stroke();
      }
      if (ai && anim) {
        const p = (t / (running ? 1100 : 3600)) % 1;
        g.strokeStyle = `rgb(116 226 180 / ${0.4 * (1 - p)})`; g.lineWidth = 1.5; g.beginPath(); g.arc(cx0, cy0, CORE + 4 + p * (running ? 60 : 26), 0, 7); g.stroke();
      }
      pings.current = pings.current.filter((p) => t - p.born < 2000);
      for (const p of pings.current) {
        const k = (t - p.born) / 2000, hit = p.hit ? balls.current.get(p.hit) : undefined;
        const x1 = hit ? hit.x : cx0 + Math.cos(p.a) * (w / 2 - 22), y1 = hit ? hit.y : cy0 + Math.sin(p.a) * (height / 2 - 16);
        const go = Math.min(1, k / 0.22), fade = k < 0.6 ? 1 : 1 - (k - 0.6) / 0.4, e = 1 - (1 - go) ** 3;
        const grad = g.createLinearGradient(cx0, cy0, x1, y1);
        grad.addColorStop(0, `rgb(${p.color} / 0)`); grad.addColorStop(1, `rgb(${p.color} / ${0.75 * fade})`);
        g.strokeStyle = grad; g.lineWidth = 1.5; g.beginPath(); g.moveTo(cx0, cy0); g.lineTo(cx0 + (x1 - cx0) * e, cy0 + (y1 - cy0) * e); g.stroke();
        if (hit) { g.strokeStyle = `rgb(${p.color} / ${fade})`; g.lineWidth = 2; g.beginPath(); g.arc(hit.x, hit.y, hit.r + 3 + k * 10, 0, 7); g.stroke(); continue; }
        if (go < 1) continue;
        g.fillStyle = `rgb(${p.color} / ${fade})`; g.beginPath(); g.arc(x1, y1, 3, 0, 7); g.fill();
        g.font = "600 12px 'Hanken Grotesk', sans-serif"; g.textAlign = x1 > cx0 ? "right" : "left"; g.textBaseline = y1 > cy0 ? "bottom" : "top";
        g.fillText(p.label, x1 + (x1 > cx0 ? -8 : 8), y1 + (y1 > cy0 ? -4 : 4));
      }
    };
    const frame = (t: number) => {
      if (t - lastPing > 260 && queue.current.length) {
        const a = queue.current.shift()!; lastPing = t;
        if (queue.current.length > 24) queue.current.splice(0, queue.current.length - 24);
        const v = a.data.verdict;
        // Point d'arrivée propre à l'actif, décalé s'il tomberait sous une bulle.
        let dir = hash(a.symbol) * Math.PI * 2;
        for (let i = 0; i < 24 && [...balls.current.values()].some((b) => Math.hypot(cx0 + Math.cos(dir) * (w / 2 - 22) - b.x, cy0 + Math.sin(dir) * (height / 2 - 16) - b.y) < b.r + 26); i++) dir += 0.26;
        pings.current.push({ a: dir, born: t, label: `${short(a.symbol)} ${Math.round(a.data.score ?? 0)}`, color: v === "buy" ? "116 226 180" : v === "watch" ? "240 201 135" : "167 159 153", hit: balls.current.has(a.symbol) ? a.symbol : undefined });
      }
      step(); place(); draw(t);
      raf = requestAnimationFrame(frame);
    };
    const seed = () => {
      const keep = new Set(positions.map((p) => p.symbol));
      for (const k of [...balls.current.keys()]) if (!keep.has(k)) balls.current.delete(k);
      positions.forEach((p, i) => {
        if (balls.current.has(p.symbol)) return;
        const a = (i / Math.max(1, positions.length)) * Math.PI * 2 - Math.PI / 2, r = radius.get(p.symbol)!;
        // Les bulles sortent du centre à l'ouverture ; sans animation, elles sont déjà en place.
        balls.current.set(p.symbol, { x: cx0 + Math.cos(a) * (anim ? 12 : w * 0.3), y: cy0 + Math.sin(a) * (anim ? 12 : height * 0.3), vx: Math.cos(a) * 9, vy: Math.sin(a) * 6, r: anim ? r * 0.35 : r, hold: false });
      });
    };
    seed();
    if (!anim) { for (let i = 0; i < 400; i++) step(); place(); draw(0); return; }
    const run = () => { cancelAnimationFrame(raf); if (seen && !document.hidden) { raf = requestAnimationFrame(frame); } };
    const io = new IntersectionObserver(([e]) => { seen = e.isIntersecting; run(); });
    io.observe(cv); document.addEventListener("visibilitychange", run);
    return () => { cancelAnimationFrame(raf); io.disconnect(); document.removeEventListener("visibilitychange", run); };
  }, [w, height, positions.map((p) => p.symbol).join()]);

  const drag = (k: string) => {
    let sx = 0, sy = 0, moved = false;
    return {
      onPointerDown: (e: React.PointerEvent<HTMLButtonElement>) => { sx = e.clientX; sy = e.clientY; moved = false; e.currentTarget.setPointerCapture(e.pointerId); const b = balls.current.get(k); if (b) b.hold = true; },
      onPointerMove: (e: React.PointerEvent) => {
        const b = balls.current.get(k);
        if (!b?.hold) return;
        if (Math.hypot(e.clientX - sx, e.clientY - sy) > 6) moved = true;
        if (moved) { const o = box.current!.getBoundingClientRect(), x = Math.min(o.width - b.r, Math.max(b.r, e.clientX - o.left)), y = Math.min(o.height - b.r, Math.max(b.r, e.clientY - o.top)); b.vx = (x - b.x) * 0.5; b.vy = (y - b.y) * 0.5; b.x = x; b.y = y; }
      },
      onPointerUp: () => { const b = balls.current.get(k); if (b) b.hold = false; }, onPointerCancel: () => { const b = balls.current.get(k); if (b) b.hold = false; },
      onClick: (e: React.MouseEvent) => { if (moved) { e.preventDefault(); moved = false; } else nav(`/actif/${encodeURIComponent(k)}`); },
    };
  };
  const handlers = useMemo(() => new Map(positions.map((p) => [p.symbol, drag(p.symbol)])), [positions.map((p) => p.symbol).join()]);
  const invested = Math.min(1, Math.max(0, 1 - cash / (equity || 1))), C = 2 * Math.PI * 62;
  const said = last && (last.kind === "analysis" ? `${last.title}, score ${Math.round(last.data.score ?? 0)}` : last.title);
  return (
    <div>
      <div ref={box} className="relative touch-pan-y select-none overflow-hidden" style={{ height }}>
        <canvas ref={canvas} aria-hidden className="absolute inset-0 size-full" />
        {positions.map((p) => {
          const r = radius.get(p.symbol) ?? 30, c = tint(p.pnl_pct);
          return (
            <button key={p.symbol} type="button" data-auto={p.managed_by === "auto" || undefined} ref={(el) => { if (el) nodes.current.set(p.symbol, el); else nodes.current.delete(p.symbol); }} {...handlers.get(p.symbol)}
              aria-label={`${p.name}, ${eur(p.value)}, ${pct(p.pnl_pct)}${p.strategy ? `, ${STRATS[p.strategy]}` : ""}`}
              className="chiffre absolute left-0 top-0 grid touch-pan-y cursor-grab place-content-center rounded-full border text-center leading-tight transition-colors duration-700 active:cursor-grabbing"
              style={{ width: r * 2, height: r * 2, color: `rgb(${c})`, borderColor: `rgb(${c} / .6)`, background: `radial-gradient(circle at 30% 22%, rgb(255 255 255 / .22), transparent 34%), radial-gradient(circle at 70% 92%, rgb(${c} / .38), transparent 55%), radial-gradient(circle at 50% 50%, transparent 45%, rgb(${c} / .22)), #0c0b0b`, boxShadow: `0 10px 30px rgb(0 0 0 / .5), inset 0 0 14px rgb(${c} / .25)` }}>
              <span className="font-semibold text-papier" style={{ fontSize: Math.max(11, Math.min(17, r * 0.34)) }}>{p.market === "commodity" && p.name.length < 9 ? p.name : short(p.symbol)}</span>
              <span style={{ fontSize: Math.max(11, Math.min(15, r * 0.3)) }}>{one(p.pnl_pct)}</span>
            </button>
          );
        })}
        <button type="button" onClick={() => nav("/direct")} aria-label={`IA ${ai ? "active" : "suspendue"}, ${eur(cash)} disponibles. Voir ce qu'elle fait`} className="absolute left-1/2 top-1/2 grid -translate-x-1/2 -translate-y-1/2 place-items-center rounded-full transition-transform duration-300 active:scale-90">
          <Perle size={158} energy={running ? 1 : ai ? 0.28 : 0.04} mood={mood} />
          <svg viewBox="0 0 128 128" className="absolute size-32 -rotate-90" aria-hidden><defs><linearGradient id="or"><stop stopColor="#b9ecd9" /><stop offset=".5" stopColor="#f3e6cf" /><stop offset="1" stopColor="#f2c6cf" /></linearGradient></defs><circle cx="64" cy="64" r="62" fill="none" stroke="#302c2a" strokeWidth="1.5" /><circle cx="64" cy="64" r="62" fill="none" stroke="url(#or)" strokeWidth="2.5" strokeLinecap="round" strokeDasharray={`${C * invested} ${C}`} className="transition-[stroke-dasharray] duration-1000" /></svg>
        </button>
      </div>
      <p className="flex h-6 items-center justify-center gap-2 px-4 text-[14px] text-brume" aria-live="off"><span key={last?.k} className="souffle truncate">{said ?? (ai ? "L'IA attend son prochain passage" : "IA suspendue, analyses en continu")}</span></p>
    </div>
  );
}
