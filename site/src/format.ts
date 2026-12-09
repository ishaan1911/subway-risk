// Small formatting helpers shared by every view.

export const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
export const DAYS_SHORT = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

export function esc(s: unknown): string {
  return String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

export function hourLabel(h: number): string {
  return `${h % 12 === 0 ? 12 : h % 12}${h < 12 ? "am" : "pm"}`;
}

// "Saturday 1am" is easy to misread as the night after Saturday, so small
// hours also name the night they belong to.
export function nightOf(day: number, hour: number): string {
  return hour < 5 ? `${DAYS[(day + 6) % 7]} night` : "";
}

export function whenLabel(day: number, hour: number): string {
  const night = nightOf(day, hour);
  return `${DAYS[day]} ${hourLabel(hour)}${night ? ` (${night})` : ""}`;
}

// Two significant figures: 23,456 -> 23,000. Exact-looking numbers would
// claim more precision than a 90% range this wide can support.
export function round2(x: number): number {
  if (!isFinite(x) || x <= 0) return x;
  const p = Math.pow(10, Math.floor(Math.log10(x)) - 1);
  return Math.round(x / p) * p;
}

// Rate per million entries -> "1 in 25,000 entries": the same number, in a
// form people can picture. Absolute risk keeps multiples ("2x the city")
// from making a tiny risk sound alarming.
export function oneIn(ratePerMillion: number): string {
  if (!(ratePerMillion > 0)) return "too few to estimate";
  return `1 in ${round2(1e6 / ratePerMillion).toLocaleString("en-US")}`;
}

export function times(x: number): string {
  if (!isFinite(x)) return "";
  return x >= 10 ? `${Math.round(x)}x` : `${x.toFixed(1)}x`;
}

export function num(x: number, digits = 1): string {
  return x.toLocaleString("en-US", { maximumFractionDigits: digits, minimumFractionDigits: digits });
}

export function catClass(cat: string): string {
  return `cat-${cat.replace(" ", "-")}`;
}

export function catSentence(cat: string): string {
  return {
    "well above": "well above the city",
    above: "above the city",
    around: "about the same as the city",
    below: "below the city",
    "well below": "well below the city",
  }[cat] ?? cat;
}
