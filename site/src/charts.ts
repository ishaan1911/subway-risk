// Charts, drawn with Observable Plot (SVG, so they stay sharp and readable
// by screen readers). Plot draws in currentColor, so the dark theme comes
// from CSS, not from per-chart settings.
import * as Plot from "@observablehq/plot";
import type { HourRow, YearRow } from "./data";
import { DAYS_SHORT, hourLabel, num, oneIn, times, whenLabel } from "./format";

const WEEK_ORDER = [1, 2, 3, 4, 5, 6, 0];   // Monday first: how most people think of a week
const ACCENT = "#ff9f45";
const MUTED = "#8b93a7";
const FROM = "#ffd666";
const TO = "#78e6c8";

function hourTicks(h: number): string {
  return h % 3 === 0 ? hourLabel(h) : "";
}

// Station week heatmap. The color domain is shared by every station (set
// from the whole network), so the same color means the same risk anywhere.
export function weekHeatmap(week: HourRow[], domain: [number, number], selected: { day: number; hour: number },
  width: number, onPick: (day: number, hour: number) => void): Element {
  const sel = week.filter((d) => d.dow === selected.day && d.hour === selected.hour);
  const el = Plot.plot({
    width, height: 230, marginLeft: 40, marginTop: 8, marginBottom: 28, padding: 0.08,
    style: { background: "transparent", fontSize: "11px" },
    x: { type: "band", domain: [...Array(24).keys()], tickFormat: hourTicks, label: null, tickSize: 0 },
    y: { type: "band", domain: WEEK_ORDER, tickFormat: (d: number) => DAYS_SHORT[d], label: null, tickSize: 0 },
    color: { type: "log", scheme: "inferno", domain, clamp: true },
    marks: [
      Plot.cell(week, {
        x: "hour", y: "dow", fill: "rate", inset: 0.5, rx: 2,
        title: (d: HourRow) =>
          `${whenLabel(d.dow, d.hour)}\n${num(d.rate)} per million entries (about ${oneIn(d.rate)})\n` +
          `90% range ${num(d.lo)} to ${num(d.hi)}\n${times(d.rate / d.city)} the city at this hour`,
        tip: { fill: "#0f121a", stroke: "#2c3445" },
      }),
      Plot.cell(sel, { x: "hour", y: "dow", stroke: "#ffffff", strokeWidth: 2, inset: -0.5, rx: 3, fill: null }),
    ],
  });
  // Clicking a cell moves the whole site (map included) to that day and hour.
  el.addEventListener("click", () => {
    const v = (el as unknown as { value?: HourRow }).value;
    if (v) onPick(v.dow, v.hour);
  });
  (el as HTMLElement).style.cursor = "pointer";
  return el;
}

export function legendFor(domain: [number, number], width: number): Element {
  return Plot.legend({
    color: { type: "log", scheme: "inferno", domain, clamp: true },
    width: Math.min(width, 320), label: "Crimes per million entries (same scale for every station)",
    ticks: [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500].filter((t) => t >= domain[0] && t <= domain[1]),
    tickFormat: (d: number) => String(d),
    style: { background: "transparent" },
  });
}

// One day at one station: the station's band (90% range) and line, the city
// as a dashed line, and the chosen hour marked.
export function dayChart(week: HourRow[], day: number, hour: number, width: number): Element {
  const d = week.filter((r) => r.dow === day);
  return Plot.plot({
    width, height: 190, marginLeft: 44, marginTop: 24, marginBottom: 28,
    style: { background: "transparent", fontSize: "11px" },
    x: { domain: [0, 23], ticks: [0, 3, 6, 9, 12, 15, 18, 21], tickFormat: hourLabel, label: null },
    y: { type: "log", label: "per million entries", grid: true, ticks: 4, tickFormat: "~s" },
    marks: [
      Plot.areaY(d, { x: "hour", y1: "lo", y2: "hi", fill: ACCENT, fillOpacity: 0.18, curve: "monotone-x" }),
      Plot.lineY(d, { x: "hour", y: "city", stroke: MUTED, strokeDasharray: "4 3", curve: "monotone-x" }),
      Plot.lineY(d, { x: "hour", y: "rate", stroke: ACCENT, strokeWidth: 2, curve: "monotone-x" }),
      Plot.ruleX([hour], { stroke: "#ffffff", strokeOpacity: 0.35 }),
      Plot.dot(d.filter((r) => r.hour === hour), { x: "hour", y: "rate", fill: "#ffffff", r: 4 }),
      Plot.text(d.slice(-1), { x: "hour", y: "city", text: () => "city", dx: -14, dy: -8, fill: MUTED }),
      Plot.tip(d, Plot.pointerX({
        x: "hour", y: "rate",
        title: (r: HourRow) => `${hourLabel(r.hour)}: ${num(r.rate)} per million (about ${oneIn(r.rate)})\ncity: ${num(r.city)}`,
        fill: "#0f121a", stroke: "#2c3445",
      })),
    ],
  });
}

// Trip planner: both stations through the chosen day.
export function tripChart(a: HourRow[], b: HourRow[], day: number, hour: number, width: number): Element {
  const pick = (rows: HourRow[], who: string) => rows.filter((r) => r.dow === day).map((r) => ({ ...r, who }));
  const data = [...pick(a, "Start"), ...pick(b, "Destination")];
  const city = pick(a, "City");
  return Plot.plot({
    width, height: 200, marginLeft: 44, marginTop: 24, marginBottom: 28,
    style: { background: "transparent", fontSize: "11px" },
    x: { domain: [0, 23], ticks: [0, 3, 6, 9, 12, 15, 18, 21], tickFormat: hourLabel, label: null },
    y: { type: "log", label: "per million entries", grid: true, ticks: 4, tickFormat: "~s" },
    color: { domain: ["Start", "Destination"], range: [FROM, TO] },
    marks: [
      Plot.rectX([0], { x1: Math.max(0, hour - 2) - 0.5, x2: Math.min(23, hour + 2) + 0.5, fill: "#ffffff", fillOpacity: 0.05 }),
      Plot.lineY(city, { x: "hour", y: "city", stroke: MUTED, strokeDasharray: "4 3", curve: "monotone-x" }),
      Plot.lineY(data, { x: "hour", y: "rate", stroke: "who", strokeWidth: 2, curve: "monotone-x" }),
      Plot.dot(data.filter((r) => r.hour === hour), { x: "hour", y: "rate", fill: "who", r: 4 }),
      Plot.ruleX([hour], { stroke: "#ffffff", strokeOpacity: 0.35 }),
      Plot.tip(data, Plot.pointerX({
        x: "hour", y: "rate", stroke: "who",
        title: (r: HourRow & { who: string }) => `${r.who}, ${hourLabel(r.hour)}: ${num(r.rate)} per million`,
        fill: "#0f121a",
      })),
    ],
  });
}

// How we know: how much better than "hour only" each method predicted the held-out year.
export function backtestChart(ll: Record<string, number>, chosen: string, width: number): Element {
  const names: Record<string, string> = {
    raw_station_x_hour: "Raw history per station and hour",
    hour_only: "City pattern only (baseline)",
    additive_model: "Bayesian: station level x city pattern",
    shape_model: "Bayesian: plus station-specific patterns",
  };
  // The raw method is so much worse that drawing it to scale would flatten
  // the differences that matter, so its bar is cut off and labeled.
  const best = Math.max(...Object.values(ll).map((v) => v - ll.hour_only));
  const floor = -0.8 * Math.max(best, 1);
  const data = Object.keys(names).filter((k) => k in ll).map((k) => {
    const gain = ll[k] - ll.hour_only;
    return { name: names[k], gain, shown: Math.max(gain, floor), cut: gain < floor, chosen: k === `${chosen}_model` };
  });
  return Plot.plot({
    width, height: 170, marginLeft: 250, marginRight: 110,
    style: { background: "transparent", fontSize: "12px" },
    x: { label: "Held-out log likelihood vs baseline (higher is better)", grid: true, domain: [floor, best * 1.05] },
    y: { label: null, domain: data.map((d) => d.name) },
    marks: [
      Plot.barX(data, { y: "name", x: "shown", fill: (d: { chosen: boolean; gain: number }) =>
        d.chosen ? ACCENT : d.gain < 0 ? "#6b3b3b" : "#3a4458" }),
      Plot.text(data.filter((d) => d.gain < 0), { y: "name", x: "shown", textAnchor: "start", dx: 6, fill: "#ffd0d0",
        text: (d: { gain: number; cut: boolean }) =>
          `${Math.round(d.gain).toLocaleString("en-US")}${d.cut ? " (bar cut off)" : ""}` }),
      Plot.ruleX([0], { stroke: MUTED }),
      Plot.text(data.filter((d) => d.gain >= 0), { y: "name", x: "shown", text: (d: { gain: number; chosen: boolean }) =>
        `${d.gain >= 0 ? "+" : ""}${Math.round(d.gain).toLocaleString("en-US")}${d.chosen ? "  chosen" : ""}`,
        textAnchor: "start", dx: 6, fill: "currentColor" }),
    ],
  });
}

// Per-ride rate by year, from the raw data (no model).
export function yearChart(years: YearRow[], key: "rate" | "serious_rate", width: number): Element {
  const pandemic = years.filter((y) => y.pandemic);
  return Plot.plot({
    width, height: 200, marginLeft: 44, marginTop: 16,
    style: { background: "transparent", fontSize: "11px" },
    x: { label: null, tickFormat: "d", ticks: years.map((y) => y.year) },
    y: { label: key === "rate" ? "victim crimes per million entries" : "serious crimes per million entries", grid: true, zero: true },
    marks: [
      Plot.rectX(pandemic, { x1: (d: YearRow) => d.year - 0.5, x2: (d: YearRow) => d.year + 0.5, fill: "#ffffff", fillOpacity: 0.05 }),
      Plot.text(pandemic.slice(0, 1), { x: (d: YearRow) => d.year + 0.5, y: () => 0, text: () => "pandemic", dy: -8, fill: MUTED }),
      Plot.lineY(years, { x: "year", y: key, stroke: ACCENT, strokeWidth: 2 }),
      Plot.dot(years, { x: "year", y: key, r: 4, stroke: ACCENT, fill: (d: YearRow) => (d.partial ? "#0b0d12" : ACCENT) }),
      Plot.tip(years, Plot.pointerX({ x: "year", y: key,
        title: (d: YearRow) => `${d.year}${d.partial ? " (so far)" : ""}: ${num(d[key], 2)} per million entries\n` +
          `${Math.round(key === "rate" ? d.crimes : d.serious).toLocaleString("en-US")} crimes, ` +
          `${(d.entries / 1e9).toFixed(2)} billion entries`, fill: "#0f121a" })),
    ],
  });
}

export function murderChart(years: YearRow[], width: number): Element {
  const data = years.filter((y) => y.murders !== undefined);
  return Plot.plot({
    width, height: 190, marginLeft: 36, marginTop: 18,
    style: { background: "transparent", fontSize: "11px" },
    x: { label: null, tickFormat: "d", type: "band" },
    y: { label: "murders in the subway system", grid: true },
    marks: [
      Plot.barY(data, { x: "year", y: "murders", fill: (d: YearRow) => (d.partial ? "#5b6275" : "#a7aec0"), inset: 6 }),
      Plot.text(data, { x: "year", y: "murders", text: (d: YearRow) => String(d.murders), dy: -8, fill: "currentColor" }),
      Plot.ruleY([0]),
    ],
  });
}
