import { AreaSeries, CandlestickSeries, ColorType, CrosshairMode, HistogramSeries, LineSeries, LineStyle, createChart, type IChartApi, type ISeriesApi, type UTCTimestamp } from "lightweight-charts";
import { useEffect, useRef, useState } from "react";
import { dateTime, eur, num, price } from "../lib/format";
import type { Candles, Point } from "../lib/types";

const C = { grid: "#14263e", text: "#93a7c1", line: "#1f3450", up: "#1fc28b", down: "#f27d76", m20: "#e6b84a", m50: "#6fa8ff", m200: "#c58bf2" };
/** La bibliothèque raisonne en UTC : on décale pour afficher l'heure locale. */
const local = (t: number) => (t - new Date(t * 1000).getTimezoneOffset() * 60) as UTCTimestamp;

function base(el: HTMLElement, height: number, daily = false): IChartApi {
  return createChart(el, {
    height, autoSize: true,
    layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: C.text, fontFamily: "IBM Plex Sans Condensed, sans-serif", fontSize: 12, panes: { separatorColor: C.line } },
    grid: { vertLines: { visible: false }, horzLines: { color: C.grid } }, crosshair: { mode: CrosshairMode.Magnet, vertLine: { color: C.text, labelBackgroundColor: C.line }, horzLine: { color: C.text, labelBackgroundColor: C.line } },
    rightPriceScale: { borderVisible: false }, timeScale: { borderVisible: false, timeVisible: !daily, secondsVisible: false, rightOffset: 2 }, localization: { locale: "fr-FR" },
    handleScroll: { vertTouchDrag: false }, kineticScroll: { touch: true, mouse: false },
  });
}
export interface Level { price: number; label: string; color: string }

export function PriceChart({ data, type, averages, levels = [], live, height = 420 }: { data: Candles; type: "candles" | "line"; averages: boolean; levels?: Level[]; live?: number | null; height?: number }) {
  const el = useRef<HTMLDivElement>(null);
  const main = useRef<ISeriesApi<"Candlestick"> | ISeriesApi<"Line"> | null>(null);
  const [at, setAt] = useState<(number | null)[] | null>(null);
  const key = JSON.stringify(levels);
  useEffect(() => {
    const daily = data.interval === "1d";
    const chart = base(el.current!, height, daily);
    const tx = (t: number) => daily ? t as UTCTimestamp : local(t);
    const rows = data.rows as number[][];
    const last = rows.at(-1)![4], digits = last >= 100 ? 2 : last >= 1 ? 4 : Math.min(10, 3 - Math.floor(Math.log10(last)));
    const fmt = { type: "custom" as const, formatter: (p: number) => price(p), minMove: 10 ** -digits };
    if (type === "candles") {
      const s = chart.addSeries(CandlestickSeries, { upColor: C.up, downColor: C.down, wickUpColor: C.up, wickDownColor: C.down, borderVisible: false, priceFormat: fmt });
      s.setData(rows.map((r) => ({ time: tx(r[0]), open: r[1], high: r[2], low: r[3], close: r[4] })));
      main.current = s;
    } else {
      const s = chart.addSeries(LineSeries, { color: C.up, lineWidth: 2, priceFormat: fmt });
      s.setData(rows.map((r) => ({ time: tx(r[0]), value: r[4] })));
      main.current = s;
    }
    if (averages) ([[6, C.m20], [7, C.m50], [8, C.m200]] as const).forEach(([i, color]) => {
      const pts = rows.filter((r) => r[i] != null).map((r) => ({ time: tx(r[0]), value: r[i] }));
      if (pts.length) chart.addSeries(LineSeries, { color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, priceFormat: fmt }).setData(pts);
    });
    for (const l of levels) main.current.createPriceLine({ price: l.price, color: l.color, lineWidth: 1, lineStyle: LineStyle.Dashed, title: l.label, axisLabelVisible: true });
    if (rows.some((r) => r[5] > 0)) {
      const v = chart.addSeries(HistogramSeries, { priceFormat: { type: "volume" }, priceScaleId: "vol", lastValueVisible: false, priceLineVisible: false });
      v.setData(rows.map((r) => ({ time: tx(r[0]), value: r[5], color: r[4] >= r[1] ? "#1fc28b55" : "#f27d7655" })));
      chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
    }
    const rsi = chart.addSeries(LineSeries, { color: C.m50, lineWidth: 1, priceLineVisible: false, priceFormat: { type: "custom", formatter: (x: number) => num(x, 0), minMove: 0.1 } }, 1);
    rsi.setData(rows.filter((r) => r[9] != null).map((r) => ({ time: tx(r[0]), value: r[9] })));
    for (const x of [30, 70]) rsi.createPriceLine({ price: x, color: C.line, lineWidth: 1, lineStyle: LineStyle.Dotted, axisLabelVisible: false, title: "" });
    const panes = chart.panes();
    panes[0].setStretchFactor(4); panes[1].setStretchFactor(1);
    chart.timeScale().setVisibleLogicalRange({ from: rows.length - Math.min(rows.length, el.current!.clientWidth < 600 ? 80 : 160), to: rows.length + 2 });
    const index = new Map(rows.map((r) => [tx(r[0]) as number, r]));
    chart.subscribeCrosshairMove((p) => setAt(p.time ? index.get(p.time as number) ?? null : null));
    return () => { main.current = null; chart.remove(); };
  }, [data, type, averages, height, key]);
  const r = (at ?? data.rows.at(-1)) as number[];
  return (
    <div>
      <div className="chiffre flex min-h-11 flex-wrap items-center gap-x-3 text-[13px] text-brume" aria-live="off">
        <span>{data.interval === "1d" ? new Date(r[0] * 1000).toLocaleDateString("fr-FR", { timeZone: "UTC" }) : dateTime(new Date(r[0] * 1000).toISOString())}</span>
        <span>O <b className="font-medium text-papier">{price(r[1])}</b></span><span>H <b className="font-medium text-papier">{price(r[2])}</b></span><span>B <b className="font-medium text-papier">{price(r[3])}</b></span><span>C <b className="font-medium text-papier">{price(r[4])}</b></span>
        <span>RSI <b className="font-medium text-papier">{num(r[9], 0)}</b></span>
        {averages && <span><i style={{ color: C.m20 }} className="not-italic">Moy. 20</i> <i style={{ color: C.m50 }} className="not-italic">50</i> <i style={{ color: C.m200 }} className="not-italic">200</i></span>}
        {live != null && !at && <span>Dernier prix <b className="font-medium text-papier">{price(live)}</b></span>}
      </div>
      <div ref={el} style={{ height }} role="img" aria-label={`Graphique de cours, dernière clôture ${price(data.rows.at(-1)![4])}`} />
    </div>
  );
}

export function EquityArea({ points, reference, height = 220 }: { points: Point[]; reference: number; height?: number }) {
  const el = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const chart = base(el.current!, height);
    const up = points.at(-1)!.v >= reference;
    const color = up ? C.up : C.down;
    const s = chart.addSeries(AreaSeries, { lineColor: color, lineWidth: 2, topColor: color + "38", bottomColor: color + "00", priceLineVisible: false, priceFormat: { type: "custom", formatter: (x: number) => eur(x), minMove: 0.01 } });
    s.setData(points.filter((p, i) => !i || p.t > points[i - 1].t).map((p) => ({ time: local(p.t), value: p.v })));
    s.createPriceLine({ price: reference, color: C.text, lineWidth: 1, lineStyle: LineStyle.Dotted, axisLabelVisible: false, title: "Départ" });
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [points, reference, height]);
  return <div ref={el} className="trace" style={{ height }} role="img" aria-label={`Évolution du capital, valeur actuelle ${eur(points.at(-1)!.v)}`} />;
}

export const SERIES = ["#1fc28b", "#6fa8ff", "#e6b84a", "#c58bf2", "#f27d76"];
export function CompareChart({ lines, height = 300 }: { lines: { name: string; points: Point[]; color: string; dashed?: boolean }[]; height?: number }) {
  const el = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const chart = base(el.current!, height, true);
    for (const l of lines) {
      const s = chart.addSeries(LineSeries, { color: l.color, lineWidth: 2, lineStyle: l.dashed ? LineStyle.Dashed : LineStyle.Solid, priceLineVisible: false, lastValueVisible: false, priceFormat: { type: "custom", formatter: (x: number) => eur(x), minMove: 0.01 } });
      s.setData(l.points.map((p) => ({ time: p.t as UTCTimestamp, value: p.v })));
    }
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [lines, height]);
  return <div ref={el} className="trace" style={{ height }} role="img" aria-label={"Comparaison des capitaux : " + lines.map((l) => `${l.name} ${eur(l.points.at(-1)?.v)}`).join(", ")} />;
}
