// One shared state for the whole site. Views subscribe and re-render when
// it changes, so the map, station page and trip planner never disagree
// about which day, hour or crime tier is showing.

export type Tier = "all" | "serious";

export type State = {
  day: number;        // 0 = Sunday
  hour: number;       // 0 to 23
  tier: Tier;
  station: string | null;              // open station page
  from: string | null;                 // trip planner
  to: string | null;
  view: "map" | "station" | "plan" | "about";
};

const listeners = new Set<(s: State, changed: Set<keyof State>) => void>();

export const state: State = {
  day: 5, hour: 23, tier: "all", station: null, from: null, to: null, view: "map",
};

export function set(patch: Partial<State>): void {
  const changed = new Set<keyof State>();
  for (const [k, v] of Object.entries(patch) as [keyof State, never][]) {
    if (state[k] !== v) { (state[k] as unknown) = v; changed.add(k); }
  }
  if (changed.size) listeners.forEach((fn) => fn(state, changed));
}

export function subscribe(fn: (s: State, changed: Set<keyof State>) => void): void {
  listeners.add(fn);
}

export function rateCol(tier: Tier): { rate: string; lo: string; hi: string } {
  return tier === "serious"
    ? { rate: "serious_rate", lo: "serious_rate_lo", hi: "serious_rate_hi" }
    : { rate: "rate", lo: "rate_lo", hi: "rate_hi" };
}
