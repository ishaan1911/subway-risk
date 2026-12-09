import "./style.css";
import { loadBasics } from "./data";
import { initMap } from "./map";
import { initPanel } from "./panel";
import { initRouter } from "./router";
import { initPlanView } from "./views/plan";
import { initStationView } from "./views/station";

async function start(): Promise<void> {
  const loading = document.querySelector<HTMLElement>("#loading")!;
  await loadBasics();                       // DuckDB starts, data loads, stations list ready
  await initMap();
  const drawer = document.querySelector<HTMLElement>("#drawer")!;
  const about = document.querySelector<HTMLElement>("#about")!;
  initStationView(drawer);
  initPlanView(drawer);
  initPanel();
  initRouter(drawer, about);
  loading.classList.add("done");
  setTimeout(() => loading.remove(), 600);
}

start().catch((err) => {
  const loading = document.querySelector<HTMLElement>("#loading");
  if (loading) loading.innerHTML = `<p>Could not load the data.</p><p class="muted small">${String(err)}</p>`;
  console.error(err);
});
