// DuckDB running inside the browser. The engine is bundled with the site
// (no CDN) and runs in a Web Worker. Data arrives as Arrow IPC files, which
// the core engine loads without extensions, so the site never depends on a
// third-party server at runtime (Parquet would need an extension download).
import * as duckdb from "@duckdb/duckdb-wasm";
import mvpWasm from "@duckdb/duckdb-wasm/dist/duckdb-mvp.wasm?url";
import mvpWorker from "@duckdb/duckdb-wasm/dist/duckdb-browser-mvp.worker.js?url";
import ehWasm from "@duckdb/duckdb-wasm/dist/duckdb-eh.wasm?url";
import ehWorker from "@duckdb/duckdb-wasm/dist/duckdb-browser-eh.worker.js?url";

const BUNDLES: duckdb.DuckDBBundles = {
  mvp: { mainModule: mvpWasm, mainWorker: mvpWorker },
  eh: { mainModule: ehWasm, mainWorker: ehWorker },
};

export const TABLES = ["stations", "station_hours", "city_hours", "station_blocks"];

let conn: duckdb.AsyncDuckDBConnection | null = null;

export async function connect(): Promise<duckdb.AsyncDuckDBConnection> {
  if (conn) return conn;
  const bundle = await duckdb.selectBundle(BUNDLES); // picks the build this browser supports
  const worker = new Worker(bundle.mainWorker!);
  const db = new duckdb.AsyncDuckDB(new duckdb.VoidLogger(), worker);
  await db.instantiate(bundle.mainModule, bundle.pthreadWorker);
  const c = await db.connect();
  // Never reach out to download extensions; everything we need is built in.
  await c.query("SET autoinstall_known_extensions = false");
  await c.query("SET autoload_known_extensions = false");
  await Promise.all(TABLES.map(async (name) => {
    const res = await fetch(new URL(`data/${name}.arrow`, document.baseURI));
    if (!res.ok) throw new Error(`data/${name}.arrow: HTTP ${res.status}`);
    await c.insertArrowFromIPCStream(new Uint8Array(await res.arrayBuffer()), { name, create: true });
  }));
  conn = c;
  return conn;
}

// Run SQL and get plain objects back (Arrow rows converted to JS).
export async function query<T = Record<string, unknown>>(sql: string): Promise<T[]> {
  const c = await connect();
  const table = await c.query(sql);
  return table.toArray().map((row) => row.toJSON() as T);
}
