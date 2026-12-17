import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";

/** Mouvement voulu : ni refusé dans les réglages du téléphone, ni coupé dans l'application. */
export const moving = () => document.documentElement.dataset.motion !== "off" && !matchMedia("(prefers-reduced-motion: reduce)").matches;
export const setMotion = (on: boolean) => { document.documentElement.dataset.motion = on ? "on" : "off"; };

const DIGITS = "0123456789";
/** Nombre à rouleaux : chaque chiffre glisse vers sa nouvelle valeur. Les rangs sont comptés depuis la droite, pour que les unités restent des unités. */
export function Roll({ text, className }: { text: string; className?: string }) {
  const [shown, setShown] = useState(() => moving() ? text.replace(/\d/g, "0") : text);
  useEffect(() => { const id = requestAnimationFrame(() => setShown(text)); return () => cancelAnimationFrame(id); }, [text]);
  const n = shown.length;
  return (
    <span className={className}>
      <span className="sr-only">{text}</span>
      <span aria-hidden className="rouleau">{[...shown].map((c, i) => {
        const d = DIGITS.indexOf(c), k = n - i;
        return d < 0 ? <span key={"s" + k} className="whitespace-pre">{c}</span> : <span key={"d" + k} className="rouleau-case"><span style={{ transform: `translateY(${-d * 10}%)`, transitionDelay: `${Math.min(k, 8) * 18}ms` }}>{[...DIGITS].map((x) => <span key={x}>{x}</span>)}</span></span>;
      })}</span>
    </span>
  );
}

/** Éclaire brièvement un prix qui vient de changer, en vert ou en corail. */
export function Flash({ value, children, className }: { value: number | null | undefined; children: ReactNode; className?: string }) {
  const el = useRef<HTMLSpanElement>(null), old = useRef(value);
  useEffect(() => {
    const a = old.current;
    old.current = value;
    if (a == null || value == null || a === value || !moving()) return;
    const c = value > a ? "31 194 139" : "242 125 118";
    el.current?.animate([{ backgroundColor: `rgb(${c} / .38)`, boxShadow: `0 0 0 4px rgb(${c} / .38)` }, { backgroundColor: `rgb(${c} / 0)`, boxShadow: `0 0 0 4px rgb(${c} / 0)` }], { duration: 900, easing: "ease-out" });
  }, [value]);
  return <span ref={el} className={"rounded-sm " + (className ?? "")}>{children}</span>;
}

/** Barre qui se remplit jusqu'à sa valeur. `from` : point d'origine, pour les barres qui partent du milieu. */
export function Bar({ value, className = "bg-emeraude", track = "bg-relief", h = "h-1.5" }: { value: number; className?: string; track?: string; h?: string }) {
  const [w, set] = useState(moving() ? 0 : value);
  useEffect(() => { const id = requestAnimationFrame(() => set(value)); return () => cancelAnimationFrame(id); }, [value]);
  return <div className={`${h} ${track} overflow-hidden rounded-full`}><div className={`h-full origin-left rounded-full transition-transform duration-700 ease-[cubic-bezier(.2,.8,.2,1)] ${className}`} style={{ transform: `scaleX(${Math.min(1, Math.max(0, w))})` }} /></div>;
}

/** Les éléments d'une liste glissent vers leur nouvelle place au lieu de sauter. Chaque enfant porte un attribut data-k. */
export function useGlide<T extends HTMLElement>(dep: unknown) {
  const ref = useRef<T>(null), seen = useRef(new Map<string, number>());
  useLayoutEffect(() => {
    const box = ref.current;
    if (!box) return;
    const top = box.getBoundingClientRect().top, next = new Map<string, number>(), first = !seen.current.size, on = moving();
    for (const c of box.querySelectorAll<HTMLElement>("[data-k]")) {
      const y = c.getBoundingClientRect().top - top, k = c.dataset.k!, was = seen.current.get(k);
      next.set(k, y);
      if (first || !on || y > innerHeight * 2) continue;
      if (was == null) c.animate([{ opacity: 0, transform: "translateY(-14px) scale(.98)" }, { opacity: 1, transform: "none" }], { duration: 380, easing: "cubic-bezier(.2,.9,.3,1)" });
      else if (Math.abs(was - y) > 1) c.animate([{ transform: `translateY(${was - y}px)` }, { transform: "none" }], { duration: 380, easing: "cubic-bezier(.2,.9,.3,1)" });
    }
    seen.current = next;
  }, [dep]);
  return ref;
}
