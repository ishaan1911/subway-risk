// Station page: opened by clicking a column (route #/station/<id>). Shows
// the station's whole week, one day hour by hour, and how far to trust it.
import { dayChart, legendFor, weekHeatmap } from "../charts";
import { byId, category, factor, rateDomain, stationWeek, standouts, summary, type Block, type Station } from "../data";
import { DAYS, catClass, catSentence, esc, num, oneIn, round2, times, whenLabel } from "../format";
import { reliabilityNotes } from "../map";
import { set, state, subscribe } from "../state";

const BOROUGHS: Record<string, string> = {
  M: "Manhattan", Bk: "Brooklyn", B: "Brooklyn", Bx: "Bronx", Q: "Queens", SI: "Staten Island",
};

let token = 0;   // ignore results from an older render that finishes late

export function boroughName(code: string): string {
  return BOROUGHS[code] ?? code;
}

export function modelNote(tier: "all" | "serious"): string {
  const b = summary[tier === "serious" ? "serious" : "crimes"];
  return b.chosen_model === "shape"
    ? "This station's weekly pattern is its own, learned from its data and pulled toward its borough's pattern where data are thin."
    : "This station's weekly pattern follows the city's, scaled to its level. We tested station-specific patterns against a year the model had not seen; " +
      "they did not predict clearly better, so the simpler model is shown.";
}

export async function renderStation(el: HTMLElement): Promise<void> {
  const id = state.station;
  const s = id ? byId.get(id) : undefined;
  const mine = ++token;
  if (!s) {
    el.innerHTML = `<div class="drawer-body"><button class="close" data-close aria-label="Close">×</button>
      <p>Unknown station.</p></div>`;
    return;
  }
  const [week, domain, blocks] = await Promise.all([
    stationWeek(s.complex_id, state.tier), rateDomain(state.tier),
    state.tier === "all" ? standouts(s.complex_id) : Promise.resolve([] as Block[]),
  ]);
  if (mine !== token) return;
  const now = week.find((r) => r.dow === state.day && r.hour === state.hour)!;
  const sorted = [...week].sort((a, b) => a.rate - b.rate);
  const safest = sorted[0], riskiest = sorted[sorted.length - 1];
  const cat = category(s, state.tier);
  const [f, flo, fhi] = factor(s, state.tier);
  const what = state.tier === "serious" ? "serious crimes" : "victim crimes";
  const notes = reliabilityNotes(s);

  el.innerHTML = `
    <div class="drawer-body">
      <button class="close" data-close aria-label="Close">×</button>
      <p class="eyebrow">${esc(boroughName(s.borough))}</p>
      <h2>${esc(s.station)} <span class="routes">${esc(s.routes)}</span></h2>
      <p class="lede"><span class="chip ${catClass(cat)}">${esc(catSentence(cat))}</span></p>
      <p class="muted">Over a typical week, ${times(f)} the city's rate (90% range ${times(flo)} to ${times(fhi)}).</p>

      <div class="stat-row">
        <div class="stat"><div class="stat-label">${whenLabel(state.day, state.hour)}</div>
          <div class="stat-value">${oneIn(now.rate)}</div>
          <div class="stat-sub">entries, ${num(now.rate)} ${what} per million<br>${times(now.rate / now.city)} the city at this hour</div></div>
      </div>
      <p class="muted small">Riskiest time here: ${whenLabel(riskiest.dow, riskiest.hour)} (${oneIn(riskiest.rate)}).
        Safest: ${whenLabel(safest.dow, safest.hour)} (${oneIn(safest.rate)}).</p>

      ${standoutSection(s, blocks)}

      <h3>Across the week</h3>
      <p class="muted small">Each cell is one hour. Click a cell to show that hour on the map.</p>
      <div class="chart" id="heat"></div>
      <div class="chart" id="heat-legend"></div>

      <h3>${esc(DAYS[state.day])}, hour by hour</h3>
      <p class="muted small"><span class="key key-accent"></span>this station (band: 90% range)
        <span class="key key-city"></span>the city</p>
      <div class="chart" id="day"></div>

      <h3>How much to trust this</h3>
      <ul class="trust">
        <li>About ${entriesLabel(s.avg_yearly_entries)} entries a year.</li>
        ${notes.map((n) => `<li class="warn">${esc(n)}</li>`).join("")}
        <li>${esc(modelNote(state.tier))}</li>
        <li>Reported crimes only, placed at stations by NYPD records. Crimes on trains count at the station where they were recorded.</li>
      </ul>

      <div class="actions">
        <a class="button" href="#/plan/${esc(s.complex_id)}">Plan a trip from here</a>
        <a class="button ghost" href="#/about">How we know</a>
      </div>
    </div>`;

  const width = el.querySelector<HTMLElement>(".drawer-body")!.clientWidth - 4;
  el.querySelector("#heat")!.append(weekHeatmap(week, domain, { day: state.day, hour: state.hour }, width,
    (day, hour) => set({ day, hour })));
  el.querySelector("#heat-legend")!.append(legendFor(domain, width));
  el.querySelector("#day")!.append(dayChart(week, state.day, state.hour, width));
}

function entriesLabel(n: number): string {
  const r = round2(n);
  return r >= 1e6 ? `${num(r / 1e6, r >= 1e7 ? 0 : 1)} million` : r.toLocaleString("en-US");
}

// What is special about this station's week, in words. Only shown where the
// model is confident (see the rule in data.ts).
function standoutSection(s: Station, blocks: Block[]): string {
  if (!blocks.length) return "";
  const area = boroughName(s.borough);
  const items = blocks.map((b) =>
    `<li><b>${esc(b.label[0].toUpperCase() + b.label.slice(1))}</b>: about ${times(b.mult)} what this station's overall
      level and the usual ${esc(area)} pattern would predict (90% range ${times(b.lo)} to ${times(b.hi)}).</li>`).join("");
  const lateRise = blocks.some((b) => b.late_night && b.mult > 1);
  const crowdDip = blocks.some((b) => b.mult < 1);
  return `<h3>What stands out here</h3>
    <ul class="trust">${items}</ul>
    ${lateRise ? `<p class="muted small">Late-night rises are common at the end of a line: crimes on overnight trains are
      often recorded at the station where the train ends its run, so part of this reflects riders on the whole line,
      not only people entering here.</p>` : ""}
    ${crowdDip ? `<p class="muted small">A dip often means unusually large crowds at that time (an event venue, say):
      more riders, so a lower rate per ride.</p>` : ""}`;
}

export function initStationView(el: HTMLElement): void {
  subscribe((_s, changed) => {
    if (state.view !== "station") return;
    if (changed.has("station") || changed.has("day") || changed.has("hour") || changed.has("tier") || changed.has("view")) {
      void renderStation(el);
    }
  });
}
