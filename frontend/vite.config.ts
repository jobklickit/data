import { defineConfig } from "vite";
import { svelte } from "@sveltejs/vite-plugin-svelte";

export default defineConfig({
  plugins: [svelte()],
  base: "/",
  build: { outDir: "../src/jobsearch/web/dist", emptyOutDir: true, sourcemap: false },
  server: {
    port: 5174,
    strictPort: true,
    cors: { origin: /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/ },
    origin: process.env.FRONTEND_DEV_URL || "http://localhost:5174",
  },
});
