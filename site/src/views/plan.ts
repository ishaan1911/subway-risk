// Trip planner (route #/plan/<from>/<to>): risk at the start and
// destination stations at the time you plan to travel, compared with the
// city, and whether leaving a little earlier or later would help.
import { tripChart } from "../charts";
import { byId, category, label, stations, stationWeek, type HourRow, type Station } from "../data";
import { DAYS, catClass, catSentence, esc, hourLabel, num, oneIn, times, whenLabel } from "../format";
import { fitTrip } from "../map";
import { set, state, subscribe } from "../state";

let token = 0;

function options(): string {
  return stations.map((s) => `<option value="${esc(label(s))}"></option>`).join("");
}

function card(role: string, cls: string, s: Station, r: HourRow): string {
  const cat = category(s, state.tier);
  return `<div class="trip-card ${cls}">
    <div class="trip-role">${role}</div>
    <div class="trip-name"><a href="#/station/${esc(s.complex_id)}">${esc(s.station)}</a> <span class="routes">${esc(s.routes)}</span></div>
    <div class="trip-num">${oneIn(r.rate)} <span class="muted">entries</span></div>
    <div class="muted small">${num(r.rate)} per million, ${times(r.rate / r.city)} the city at this hour</div>
    <div class="small"><span class="chip ${catClass(cat)}">${esc(catSentence(cat))}</span></div>
  </div>`;
}

// Combined rate at both stations for each hour of the week (0 = Sunday midnight).
function combined(a: HourRow[], b: HourRow[]): number[] {
  return a.map((r, i) => r.rate + b[i].rate);
}

function shiftAdvice(a: HourRow[], b: HourRow[]): string {
  const both = combined(a, b);
  const now = state.day * 24 + state.hour;
  let best = now;
  for (let k = -2; k <= 2; k++) {
    const h = (now + k + 168) % 168;
    if (both[h] < both[best] * 0.999) best = h;
  }
  const cut = 1 - both[best] / both[now];
  if (best === now || cut < 0.1) {
    return "Within two hours either way, the risk at these stations barely changes.";
  }
  const when = Math.floor(best / 24) === state.day ? hourLabel(best % 24) : whenLabel(Math.floor(best / 24), best % 24);
  const dir = ((best - now + 168) % 168) < 84 ? "later" : "earlier";
  return `Traveling at <b>${when}</b> (${dir}) instead would cut the combined risk at both stations by about
    <b>${Math.round(cut * 100)}%</b>. <a href="#" data-shift="${best}">Show that time</a>`;
}

export async function renderPlan(el: HTMLElement): Promise<void> {
  const mine = ++token;
  const from = state.from ? byId.get(state.from) : undefined;
  const to = state.to ? byId.get(state.to) : undefined;
  el.innerHTML = `
    <div class="drawer-body">
      <a class="close" href="#/" aria-label="Close">×</a>
      <p class="eyebrow">Trip planner</p>
      <h2>How risky are my stations?</h2>
      <p class="muted small">Pick two stations by typing, or click columns on the map: first your start, then your destination.</p>
      <datalist id="station-list">${options()}</datalist>
      <label class="field"><span>From</span>
        <input id="from" list="station-list" placeholder="Start station" autocomplete="off" value="${from ? esc(label(from)) : ""}"></label>
      <label class="field"><span>To</span>
        <input id="to" list="station-list" placeholder="Destination" autocomplete="off" value="${to ? esc(label(to)) : ""}"></label>
      <div class="field-row">
        <label class="field"><span>Day</span><select id="plan-day">${DAYS.map((d, i) =>
          `<option value="${i}" ${i === state.day ? "selected" : ""}>${d}</option>`).join("")}</select></label>
        <label class="field"><span>Time</span><select id="plan-hour">${[...Array(24).keys()].map((h) =>
          `<option value="${h}" ${h === state.hour ? "selected" : ""}>${hourLabel(h)}</option>`).join("")}</select></label>
        <button id="swap" class="ghost" title="Swap start and destination" ${from && to ? "" : "disabled"}>Swap</button>
      </div>
      <div id="trip-result"></div>
    </div>`;

  const pick = (input: HTMLInputElement, which: "from" | "to") => {
    input.onchange = () => {
      const s = stations.find((x) => label(x) === input.value.trim());
      if (!s) return;
      const f = which === "from" ? s.complex_id : state.from;
      const t = which === "to" ? s.complex_id : state.to;
      location.hash = `#/plan/${f ?? ""}${t ? `/${t}` : ""}`;
    };
  };
  pick(el.querySelector<HTMLInputElement>("#from")!, "from");
  pick(el.querySelector<HTMLInputElement>("#to")!, "to");
  el.querySelector<HTMLSelectElement>("#plan-day")!.onchange = (e) => set({ day: Number((e.target as HTMLSelectElement).value) });
  el.querySelector<HTMLSelectElement>("#plan-hour")!.onchange = (e) => set({ hour: Number((e.target as HTMLSelectElement).value) });
  el.querySelector<HTMLButtonElement>("#swap")!.onclick = () => {
    if (state.from && state.to) location.hash = `#/plan/${state.to}/${state.from}`;
  };

  const out = el.querySelector<HTMLElement>("#trip-result")!;
  if (!from || !to) return;
  const [a, b] = await Promise.all([stationWeek(from.complex_id, state.tier), stationWeek(to.complex_id, state.tier)]);
  if (mine !== token) return;
  const i = state.day * 24 + state.hour;
  const width = el.querySelector<HTMLElement>(".drawer-body")!.clientWidth - 4;
  out.innerHTML = `
    <h3>${esc(whenLabel(state.day, state.hour))}</h3>
    <div class="trip-cards">${card("Start", "from", from, a[i])}${card("Destination", "to", to, b[i])}</div>
    <p class="advice">${shiftAdvice(a, b)}</p>
    <h3>Through the day</h3>
    <p class="muted small"><span class="key key-from"></span>start <span class="key key-to"></span>destination
      <span class="key key-city"></span>city. Shaded: two hours either side of your time.</p>
    <div class="chart" id="trip-chart"></div>
    <p class="caveat">This covers the two stations, not the ride between them: NYPD records crimes on trains at a station, so
      we cannot rate a stretch of track. Numbers are reported crimes per entry, so they describe how often riders at a
      station became victims, not a prediction for you.</p>`;
  out.querySelector("#trip-chart")!.append(tripChart(a, b, state.day, state.hour, width));
  out.querySelector<HTMLAnchorElement>("[data-shift]")?.addEventListener("click", (e) => {
    e.preventDefault();
    const h = Number((e.target as HTMLElement).dataset.shift);
    set({ day: Math.floor(h / 24), hour: h % 24 });
  });
}

export function initPlanView(el: HTMLElement): void {
  subscribe((_s, changed) => {
    if (state.view !== "plan") return;
    if (["from", "to", "day", "hour", "tier", "view"].some((k) => changed.has(k as never))) void renderPlan(el);
    if ((changed.has("from") || changed.has("to") || changed.has("view")) && state.from && state.to) fitTrip(state.from, state.to);
  });
}
