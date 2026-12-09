// Every question the site asks the data, in one place.
import { query } from "./db";
import { rateCol, type Tier } from "./state";

export type Station = {
  complex_id: string; station: string; routes: string; borough: string; lat: number; lon: number;
  category: string; factor: number; factor_lo: number; factor_hi: number;
  serious_category: string; serious_factor: number; serious_factor_lo: number; serious_factor_hi: number;
  avg_yearly_entries: number; pct_shared: number; low_entries: boolean; shared_heavy: boolean;
};

export type HourRow = { dow: number; hour: number; rate: number; lo: number; hi: number; city: number };

export type YearRow = {
  year: number; crimes: number; serious: number; entries: number; pandemic: boolean; partial: boolean;
  rate: number; serious_rate: number;
  murders?: number; murders_through?: string; murders_per_billion?: number; murders_source?: string; murders_note?: string;
};

export type Backtest = {
  chosen_model: "additive" | "shape";
  log_likelihood: Record<string, number>;
  shape_vs_additive: { gain: number; se: number };
  station_total_coverage_90: number;
  diagnostics: { max_r_hat: number; min_ess_bulk: number; divergences: number };
  published: { model: string; years: [number, number]; rates_at_year: number };
  train_years: number[]; test_year: number;
};

export type Summary = {
  crimes: Backtest; serious: Backtest;
  station_categories: Record<string, number>; serious_station_categories: Record<string, number>;
  stations: number; data_through: string; years: YearRow[];
  thresholds: { low_entries: number; high_shared_pct: number };
};

export let stations: Station[] = [];
export const byId = new Map<string, Station>();
export let summary: Summary;

export async function loadBasics(): Promise<void> {
  const [rows, s] = await Promise.all([
    query<Station>("SELECT * FROM stations ORDER BY station"),
    fetch(new URL("data/summary.json", document.baseURI)).then((r) => {
      if (!r.ok) throw new Error(`data/summary.json: HTTP ${r.status}`);
      return r.json() as Promise<Summary>;
    }),
  ]);
  stations = rows;
  rows.forEach((r) => byId.set(r.complex_id, r));
  summary = s;
}

export function category(s: Station, tier: Tier): string {
  return tier === "serious" ? s.serious_category : s.category;
}

export function factor(s: Station, tier: Tier): [number, number, number] {
  return tier === "serious"
    ? [s.serious_factor, s.serious_factor_lo, s.serious_factor_hi]
    : [s.factor, s.factor_lo, s.factor_hi];
}

export function label(s: Station): string {
  return `${s.station} (${s.routes})`;
}

const sqlStr = (s: string) => `'${s.replace(/'/g, "''")}'`;

// All stations at one day and hour, for the map.
export async function stationsAt(day: number, hour: number, tier: Tier) {
  const c = rateCol(tier);
  return query<{ complex_id: string; rate: number; lo: number; hi: number; city: number }>(`
    SELECT h.complex_id, h.${c.rate} AS rate, h.${c.lo} AS lo, h.${c.hi} AS hi, c.${c.rate} AS city
    FROM station_hours h JOIN city_hours c ON c.dow = h.dow AND c.hour = h.hour
    WHERE h.dow = ${day | 0} AND h.hour = ${hour | 0}
  `);
}

// One station's full week next to the city's.
export async function stationWeek(id: string, tier: Tier): Promise<HourRow[]> {
  const c = rateCol(tier);
  return query<HourRow>(`
    SELECT h.dow, h.hour, h.${c.rate} AS rate, h.${c.lo} AS lo, h.${c.hi} AS hi, c.${c.rate} AS city
    FROM station_hours h JOIN city_hours c ON c.dow = h.dow AND c.hour = h.hour
    WHERE h.complex_id = ${sqlStr(id)}
    ORDER BY h.dow, h.hour
  `);
}

export type Block = { complex_id: string; block: number; label: string; mult: number; lo: number; hi: number; late_night: boolean };

// Parts of the week where a station clearly departs from what its overall
// level and its borough's pattern predict: the 90% range excludes 1 and the
// effect is at least 1.5x either way. Empty when the simpler model was chosen.
const BLOCK_RULE = "(lo > 1 AND mult >= 1.5) OR (hi < 1 AND mult <= 1 / 1.5)";

export async function standouts(id: string): Promise<Block[]> {
  return query<Block>(`SELECT * FROM station_blocks WHERE complex_id = ${sqlStr(id)} AND (${BLOCK_RULE})
                       ORDER BY abs(ln(mult)) DESC LIMIT 3`);
}

export async function strongestStandouts(n: number): Promise<(Block & { station: string; routes: string })[]> {
  return query(`SELECT b.*, s.station, s.routes FROM station_blocks b JOIN stations s USING (complex_id)
                WHERE ${BLOCK_RULE} AND b.mult > 1
                QUALIFY row_number() OVER (PARTITION BY b.complex_id ORDER BY b.lo DESC) = 1
                ORDER BY b.lo DESC LIMIT ${n | 0}`);
}

// Color range shared by every station heatmap (2nd to 98th percentile of
// all station-hours), so the same color means the same risk anywhere.
const domains = new Map<Tier, [number, number]>();
export async function rateDomain(tier: Tier): Promise<[number, number]> {
  if (!domains.has(tier)) {
    const c = rateCol(tier);
    const [r] = await query<{ lo: number; hi: number }>(
      `SELECT quantile_cont(${c.rate}, 0.02) AS lo, quantile_cont(${c.rate}, 0.98) AS hi FROM station_hours`);
    domains.set(tier, [Math.max(r.lo, 1e-3), r.hi]);
  }
  return domains.get(tier)!;
}

export async function cityWeek(tier: Tier) {
  const c = rateCol(tier);
  return query<{ dow: number; hour: number; rate: number }>(
    `SELECT dow, hour, ${c.rate} AS rate FROM city_hours ORDER BY dow, hour`);
}
