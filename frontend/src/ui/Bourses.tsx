import { useEffect, useState } from "react";
import { cx } from "./kit";

/** Bourses du monde, avec l'heure de Paris. Calculé dans le navigateur avec le fuseau de chaque place : changements d'heure compris, jours fériés non. */
const PLACES: [string, string, [number, number], [number, number]][] = [
  ["Tokyo", "Asia/Tokyo", [9, 0], [15, 30]], ["Hong Kong", "Asia/Hong_Kong", [9, 30], [16, 0]], ["Paris", "Europe/Paris", [9, 0], [17, 30]],
  ["Londres", "Europe/London", [8, 0], [16, 30]], ["Francfort", "Europe/Berlin", [9, 0], [17, 30]], ["New York", "America/New_York", [9, 30], [16, 0]],
];
const local = (tz: string, d: Date) => { const p = Object.fromEntries(new Intl.DateTimeFormat("en-GB", { timeZone: tz, weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(d).map((x) => [x.type, x.value])); return { day: p.weekday, min: +p.hour * 60 + +p.minute }; };
/** Heure de Paris correspondant à une heure locale de la place, aujourd'hui. */
function paris(tz: string, [h, m]: [number, number], d: Date) {
  const off = (z: string) => { const t = local(z, d); return t.min; };
  let x = h * 60 + m - (off(tz) - off("Europe/Paris"));
  x = ((x % 1440) + 1440) % 1440;
  return `${Math.floor(x / 60)} h${x % 60 ? String(x % 60).padStart(2, "0") : ""}`;
}

export function Bourses() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => { const t = setInterval(() => setNow(new Date()), 30_000); return () => clearInterval(t); }, []);
  const rows = PLACES.map(([name, tz, a, b]) => { const t = local(tz, now), open = !["Sat", "Sun"].includes(t.day) && t.min >= a[0] * 60 + a[1] && t.min < b[0] * 60 + b[1]; return { name, open, hours: `${paris(tz, a, now)} à ${paris(tz, b, now)}` }; });
  const week = !["Sat", "Sun"].includes(local("Europe/Paris", now).day);
  return (
    <div className="-mx-5 mb-5 flex gap-2 overflow-x-auto px-5 [scrollbar-width:none]" role="list" aria-label="Bourses du monde, heure de Paris">
      {[...rows, { name: "Cryptos", open: true, hours: "24 h sur 24" }, { name: "Devises", open: week, hours: "24 h sur 24 en semaine" }].map((r) => (
        <div key={r.name} role="listitem" className={cx("shrink-0 rounded-2xl border px-3.5 py-2", r.open ? "border-emeraude/40" : "border-ligne")}>
          <p className="flex items-center gap-2 text-[14px] font-medium"><span aria-hidden className={cx("size-1.5 rounded-full", r.open ? "bg-emeraude" : "bg-ligne")} />{r.name}<span className="sr-only">{r.open ? ", ouverte" : ", fermée"}</span></p>
          <p className="chiffre text-[12px] text-brume">{r.hours}</p>
        </div>
      ))}
    </div>
  );
}
