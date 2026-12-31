import { defineConfig } from "vite";
import { svelte } from "@sveltejs/vite-plugin-svelte";

// The URL Vite prints must serve the same search API as the Python entry page.
const origin = process.env.FRONTEND_DEV_URL || "http://localhost:5174";
const backend =
  origin === "http://127.0.0.1:5175"
    ? "http://127.0.0.1:8002"
    : origin === "http://127.0.0.1:5174"
      ? "http://127.0.0.1:8001"
      : undefined;

export default defineConfig({
  plugins: [svelte()],
  base: "/",
  build: { outDir: "../src/jobsearch/web/dist", emptyOutDir: true, sourcemap: false },
  server: {
    port: 5174,
    strictPort: true,
    cors: { origin: /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/ },
    origin,
    proxy: backend
      ? { "^/(web/|static/|api/|openapi[.]json|docs/api[.]md|llms[.]txt|[.]well-known/)": backend }
      : undefined,
  },
});
