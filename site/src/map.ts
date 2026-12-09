// The 3D map: every station is a column. Height = risk per ride at the
// chosen day and hour; color = how the station compares with the city over
// a typical week. A planned trip is drawn as an arc between two stations.
// MapLibre 5, not 6: deck.gl's interleaved mode (columns and 3D buildings
// sharing one depth buffer) reads MapLibre internals that version 6 removed.
import maplibregl from "maplibre-gl";
import type { StyleSpecification, LayerSpecification } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { Protocol } from "pmtiles";
import { layers, namedFlavor } from "@protomaps/basemaps";
import { MapboxOverlay } from "@deck.gl/mapbox";
import { ArcLayer, ColumnLayer, ScatterplotLayer } from "@deck.gl/layers";
import type { PickingInfo } from "@deck.gl/core";
import { byId, category, stationsAt, type Station } from "./data";
import { catClass, catSentence, esc, num, oneIn, times, whenLabel } from "./format";
import { state, subscribe } from "./state";

type Col = Station & { rate: number; lo: number; hi: number; city: number };

export const CATEGORY_COLORS: Record<string, [number, number, number]> = {
  "well above": [255, 90, 78], above: [255, 159, 69], around: [139, 147, 167],
  below: [79, 179, 255], "well below": [61, 123, 255],
};
const HEIGHT_PER_SQRT_RATE = 260; // meters; square root so one extreme station does not flatten the rest
const FROM_COLOR: [number, number, number] = [255, 214, 102];
const TO_COLOR: [number, number, number] = [120, 230, 200];

let overlay: MapboxOverlay;
let map: maplibregl.Map;
let rows: Col[] = [];
let flat = false;

async function baseStyle(): Promise<StyleSpecification> {
  const url = new URL("data/nyc.pmtiles", document.baseURI).href;
  // A dev server answers a missing file with index.html, so a plain "does it exist"
  // check is not enough: read the first 7 bytes and look for the PMTiles signature.
  const head = await fetch(url, { headers: { Range: "bytes=0-6" } }).catch(() => null);
  const magic = head?.ok ? new TextDecoder().decode((await head.arrayBuffer()).slice(0, 7)) : "";
  if (magic !== "PMTiles") {
    return { version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": "#0b0d12" } }] };
  }
  const protocol = new Protocol();
  maplibregl.addProtocol("pmtiles", protocol.tile);
  // No labels: the basemap stays quiet and needs no font files from other servers.
  const base = layers("protomaps", namedFlavor("dark")).map((l): LayerSpecification =>
    l.id === "buildings"
      ? {
          id: "buildings-3d", type: "fill-extrusion", source: "protomaps", "source-layer": "buildings",
          minzoom: 13, filter: ["in", ["get", "kind"], ["literal", ["building", "building_part"]]],
          paint: {
            "fill-extrusion-color": "#1c212c",
            "fill-extrusion-height": ["coalesce", ["get", "height"], 12],
            "fill-extrusion-base": ["coalesce", ["get", "min_height"], 0],
            "fill-extrusion-opacity": 0.85,
          },
        }
      : l);
  return {
    version: 8,
    sources: {
      protomaps: {
        type: "vector", url: `pmtiles://${url}`,
        attribution: '<a href="https://protomaps.com">Protomaps</a> © <a href="https://openstreetmap.org">OpenStreetMap</a>',
      },
    },
    layers: base,
  };
}

function lowConfidence(d: Station): boolean {
  return d.low_entries || d.shared_heavy;
}

export function reliabilityNotes(d: Station): string[] {
  return [
    d.low_entries ? "Few riders enter here, so risk per entry may be overstated." : "",
    d.shared_heavy
      ? `Lower confidence: ${Math.round(d.pct_shared)}% of its crimes had an unclear location and were shared with stations of the same name.`
      : "",
  ].filter(Boolean);
}

function tooltip(info: PickingInfo<Col>) {
  const d = info.object;
  if (!d) return null;
  const cat = category(d, state.tier);
  const what = state.tier === "serious" ? "serious crimes" : "victim crimes";
  const hint = state.view === "plan"
    ? (state.from && !state.to ? "Click to set as your destination" : "Click to set as your starting station")
    : "Click for this station's full week";
  return {
    html: `<div class="tip-title">${esc(d.station)} <span class="tip-routes">${esc(d.routes)}</span></div>
      <div class="tip-when">${whenLabel(state.day, state.hour)}</div>
      <div><b>${num(d.rate)}</b> ${what} per million entries</div>
      <div class="tip-muted">About ${oneIn(d.rate)} entries. 90% range ${num(d.lo)} to ${num(d.hi)}.</div>
      <div class="tip-gap">${times(d.rate / d.city)} the city rate at this hour</div>
      <div class="tip-gap"><span class="chip ${catClass(cat)}">${esc(catSentence(cat))}</span></div>
      <div class="tip-muted">over a typical week</div>
      ${reliabilityNotes(d).map((n) => `<div class="tip-note">${esc(n)}</div>`).join("")}
      <div class="tip-hint">${hint}</div>`,
    className: "tip",
  };
}

function onClick(info: PickingInfo<Col>): void {
  const d = info.object;
  if (!d) return;
  if (state.view === "plan") {
    if (!state.from || (state.from && state.to)) location.hash = `#/plan/${d.complex_id}`;
    else location.hash = `#/plan/${state.from}/${d.complex_id}`;
    return;
  }
  location.hash = `#/station/${d.complex_id}`;
}

function draw(): void {
  if (!overlay) return;
  const sel = new Set([state.view === "station" ? state.station : null, state.from, state.to].filter(Boolean));
  const ring = rows.filter((r) => sel.has(r.complex_id));
  const from = state.from ? byId.get(state.from) : undefined;
  const to = state.to ? byId.get(state.to) : undefined;
  const layersOut = [
    new ColumnLayer<Col>({
      id: "stations",
      data: rows,
      diskResolution: 18,
      radius: 120,
      extruded: !flat,
      elevationScale: HEIGHT_PER_SQRT_RATE,
      getPosition: (d) => [d.lon, d.lat],
      getElevation: (d) => Math.sqrt(d.rate),
      getFillColor: (d) => {
        const c = CATEGORY_COLORS[category(d, state.tier)];
        const dim = sel.size > 0 && !sel.has(d.complex_id) ? 0.55 : 1;   // focus the selection
        return [c[0], c[1], c[2], Math.round((lowConfidence(d) ? 110 : 235) * dim)];
      },
      pickable: true,
      autoHighlight: true,
      highlightColor: [255, 255, 255, 90],
      onClick,
      transitions: { getElevation: 450, getFillColor: 300 },
      updateTriggers: {
        getFillColor: [state.tier, [...sel].join()],
        getElevation: [state.day, state.hour, state.tier],
      },
    }),
    new ScatterplotLayer<Col>({
      id: "selected",
      data: ring,
      getPosition: (d) => [d.lon, d.lat],
      getRadius: 230,
      stroked: true,
      filled: false,
      lineWidthMinPixels: 2,
      getLineColor: (d) => d.complex_id === state.from ? [...FROM_COLOR, 255]
        : d.complex_id === state.to ? [...TO_COLOR, 255] : [255, 255, 255, 230],
      updateTriggers: { getLineColor: [state.from, state.to] },
    }),
  ];
  if (from && to) {
    layersOut.push(new ArcLayer({
      id: "trip",
      data: [{ from, to }],
      getSourcePosition: (d: { from: Station }) => [d.from.lon, d.from.lat, 0],
      getTargetPosition: (d: { to: Station }) => [d.to.lon, d.to.lat, 0],
      getSourceColor: [...FROM_COLOR, 255],
      getTargetColor: [...TO_COLOR, 255],
      getWidth: 4,
      getHeight: 0.6,
      greatCircle: false,
    }) as never);
  }
  overlay.setProps({ layers: layersOut });
}

async function refresh(): Promise<void> {
  const at = await stationsAt(state.day, state.hour, state.tier);
  rows = at.flatMap((r) => {
    const s = byId.get(r.complex_id);
    return s ? [{ ...s, ...r }] : [];
  });
  draw();
  refreshed.forEach((fn) => fn());
}

const refreshed: (() => void)[] = [];
export function onRefresh(fn: () => void): void {
  refreshed.push(fn);
}

export function cityRateNow(): number {
  return rows[0]?.city ?? 0;
}

export function flyToStation(id: string): void {
  const s = byId.get(id);
  if (!s || !map) return;
  // Shift the station left of center (or up on phones) so the drawer does not
  // cover it. An offset, not padding: padding passed to flyTo stays on the map
  // and would skew every later camera move.
  const offset: [number, number] = window.innerWidth > 900 ? [-210, 40] : [0, -150];
  map.flyTo({ center: [s.lon, s.lat], zoom: Math.max(map.getZoom(), 12.4), offset,
    pitch: flat ? 0 : 58, duration: 1400, essential: true });
}

export function fitTrip(a: string, b: string): void {
  const s = byId.get(a), t = byId.get(b);
  if (!s || !t || !map) return;
  const bounds = new maplibregl.LngLatBounds([s.lon, s.lat], [s.lon, s.lat]).extend([t.lon, t.lat]);
  const wide = window.innerWidth > 900;
  // fitBounds frames a tilted map badly (it sizes for a flat view, so the far
  // station can end up under the drawer). Work out the flat camera, then pull
  // back a little to make room for the tilt.
  const cam = map.cameraForBounds(bounds, {
    padding: { top: 140, bottom: wide ? 140 : 340, left: wide ? 400 : 60, right: wide ? 480 : 60 },
    bearing: map.getBearing(),
  });
  if (!cam) return;
  map.flyTo({ center: cam.center, zoom: Math.min((cam.zoom ?? 12) - (flat ? 0 : 0.6), 13.5),
    pitch: flat ? 0 : 55, duration: 1400, essential: true });
}

export function setFlat(on: boolean): void {
  flat = on;
  map?.easeTo({ pitch: on ? 0 : 55, bearing: on ? 0 : -20, duration: 800 });
  draw();
}

export async function initMap(): Promise<void> {
  map = new maplibregl.Map({
    container: "map",
    style: await baseStyle(),
    center: [-73.94, 40.72],
    zoom: 11.2,
    pitch: 55,
    bearing: -20,
    maxPitch: 75,
    attributionControl: { compact: true },
  });
  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "bottom-right");
  overlay = new MapboxOverlay({
    interleaved: true,
    getTooltip: tooltip,
    getCursor: ({ isHovering }) => (isHovering ? "pointer" : "grab"),
  });
  map.addControl(overlay);
  subscribe((_s, changed) => {
    if (changed.has("day") || changed.has("hour") || changed.has("tier")) void refresh();
    else if (changed.has("station") || changed.has("from") || changed.has("to") || changed.has("view")) draw();
  });
  await refresh();
}

