// Hash routes, so every view has a link you can share and the back button works:
//   #/                     map
//   #/station/<id>         station page
//   #/plan[/<from>[/<to>]] trip planner
//   #/about                How we know
import { byId } from "./data";
import { flyToStation } from "./map";
import { renderAbout } from "./views/about";
import { set, state } from "./state";

function parse(): Partial<typeof state> {
  const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  const known = (id?: string) => (id && byId.has(id) ? id : null);
  if (parts[0] === "station" && known(parts[1])) return { view: "station", station: parts[1], from: null, to: null };
  if (parts[0] === "plan") return { view: "plan", station: null, from: known(parts[1]), to: known(parts[2]) };
  if (parts[0] === "about") return { view: "about", station: null, from: null, to: null };
  return { view: "map", station: null, from: null, to: null };
}

export function initRouter(drawer: HTMLElement, about: HTMLElement): void {
  const apply = () => {
    const before = { view: state.view, station: state.station };
    const next = parse();
    set(next);
    drawer.hidden = !(state.view === "station" || state.view === "plan");
    about.hidden = state.view !== "about";
    document.body.dataset.view = state.view;
    // The station and plan views re-render themselves when the state changes;
    // the About page is static, so it renders here.
    if (state.view === "station" && before.station !== state.station && state.station) flyToStation(state.station);
    if (state.view === "about" && before.view !== "about") {
      void renderAbout(about);
      about.scrollTop = 0;
    }
    document.querySelectorAll<HTMLAnchorElement>(".nav a").forEach((a) =>
      a.classList.toggle("on", a.dataset.view === state.view || (a.dataset.view === "map" && state.view === "station")));
  };
  window.addEventListener("hashchange", apply);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.view !== "map") location.hash = "#/";
  });
  drawer.addEventListener("click", (e) => {
    if ((e.target as HTMLElement).closest("[data-close]")) location.hash = "#/";
  });
  apply();
}
