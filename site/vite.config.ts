import { defineConfig } from "vite";

export default defineConfig({
  // Relative paths so the built site works at any URL, including a GitHub Pages project page.
  base: "./",
  build: { target: "es2022" },
  optimizeDeps: { exclude: ["@duckdb/duckdb-wasm"] },
});
