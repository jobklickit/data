import test from "node:test";
import assert from "node:assert/strict";

test("Vite routes local and production-backed searches to separate APIs", async () => {
  const previous = process.env.FRONTEND_DEV_URL;
  try {
    for (const [port, api] of [
      [5174, 8001],
      [5175, 8002],
    ]) {
      process.env.FRONTEND_DEV_URL = "http://127.0.0.1:" + port;
      const { default: config } = await import("../vite.config.ts?port=" + port);
      const routes = Object.entries(config.server.proxy);
      const target = (path) => routes.find(([pattern]) => new RegExp(pattern).test(path))?.[1];
      for (const path of [
        "/web/config",
        "/web/search?q=x",
        "/web/personalized",
        "/web/jobs/abc",
        "/static/favicon.png",
      ])
        assert.equal(target(path), "http://127.0.0.1:" + api);
      for (const path of ["/", "/jobs/abc", "/src/main.ts", "/@vite/client"])
        assert.equal(target(path), undefined);
    }
  } finally {
    if (previous === undefined) delete process.env.FRONTEND_DEV_URL;
    else process.env.FRONTEND_DEV_URL = previous;
  }
});
