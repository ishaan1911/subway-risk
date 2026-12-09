// The left panel: navigation, station search, and the controls that move
// the whole site (tier, day, hour, play, flat view).
import { label, stations, summary } from "./data";
import { DAYS, hourLabel, nightOf, num, oneIn } from "./format";
import { cityRateNow, onRefresh, setFlat } from "./map";
import { set, state, subscribe, type Tier } from "./state";

let playing = 0;

function stopPlay(btn: HTMLButtonElement): void {
  if (!playing) return;
  clearInterval(playing);
  playing = 0;
  btn.textContent = "Play 24 hours";
  btn.classList.remove("on");
}

function updateLabels(): void {
  const night = nightOf(state.day, state.hour);
  document.querySelector("#hour-label")!.innerHTML =
    `${DAYS[state.day]}, ${hourLabel(state.hour)}${night ? ` <span class="night">${night}</span>` : ""}`;
  document.querySelector<HTMLInputElement>("#hour")!.value = String(state.hour);
  document.querySelector<HTMLSelectElement>("#day")!.value = String(state.day);
  document.querySelectorAll<HTMLButtonElement>("[data-tier]").forEach((x) =>
    x.classList.toggle("on", x.dataset.tier === state.tier));
}

function updateCityRate(): void {
  const city = cityRateNow();
  if (!city) return;
  const what = state.tier === "serious" ? "serious crimes" : "victim crimes";
  document.querySelector("#city-rate")!.innerHTML =
    `Citywide at this hour: <b>${num(city)}</b> ${what} per million entries, about ${oneIn(city)} entries.`;
}

export function initPanel(): void {
  const slider = document.querySelector<HTMLInputElement>("#hour")!;
  const day = document.querySelector<HTMLSelectElement>("#day")!;
  const play = document.querySelector<HTMLButtonElement>("#play")!;
  const flat = document.querySelector<HTMLButtonElement>("#flat")!;
  const search = document.querySelector<HTMLInputElement>("#search")!;

  slider.oninput = () => set({ hour: Number(slider.value) });
  day.onchange = () => set({ day: Number(day.value) });
  document.querySelectorAll<HTMLButtonElement>("[data-tier]").forEach((b) => {
    b.onclick = () => set({ tier: b.dataset.tier as Tier });
  });
  let isFlat = false;
  flat.onclick = () => {
    isFlat = !isFlat;
    flat.textContent = isFlat ? "3D view" : "Flat view";
    flat.classList.toggle("on", isFlat);
    setFlat(isFlat);
  };
  play.onclick = () => {
    if (playing) return stopPlay(play);
    play.textContent = "Pause";
    play.classList.add("on");
    playing = window.setInterval(() => set({ hour: (state.hour + 1) % 24 }), 800);
  };

  // Station search: the browser's own suggestion list, no extra library.
  document.querySelector("#search-list")!.innerHTML =
    stations.map((s) => `<option value="${label(s).replace(/"/g, "&quot;")}"></option>`).join("");
  search.onchange = () => {
    const s = stations.find((x) => label(x) === search.value.trim());
    if (s) { location.hash = `#/station/${s.complex_id}`; search.value = ""; search.blur(); }
  };

  // Arrow keys step through the hours when nothing else has focus.
  document.addEventListener("keydown", (e) => {
    const t = e.target as HTMLElement;
    if (["INPUT", "SELECT", "TEXTAREA"].includes(t.tagName)) return;
    if (e.key === "ArrowRight") set({ hour: (state.hour + 1) % 24 });
    if (e.key === "ArrowLeft") set({ hour: (state.hour + 23) % 24 });
  });

  document.querySelector("#data-note")!.textContent =
    `Data through ${summary.data_through}. Rates at ${summary.crimes.published.rates_at_year} levels.`;

  document.querySelector("#collapse")?.addEventListener("click", () => document.body.classList.toggle("panel-min"));

  subscribe((_s, changed) => {
    updateLabels();
    if (changed.has("view") && state.view !== "map" && state.view !== "station") stopPlay(play);
  });
  onRefresh(updateCityRate);
  updateLabels();
  updateCityRate();
}
