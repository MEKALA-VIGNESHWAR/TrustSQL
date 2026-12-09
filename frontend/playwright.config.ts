import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 30_000,
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:4177",
    channel: "msedge",
    headless: true,
    viewport: { width: 1280, height: 800 },
  },
  webServer: {
    command: "node_modules\\.bin\\vite.cmd --host 127.0.0.1 --port 4177 --strictPort",
    url: "http://127.0.0.1:4177",
    reuseExistingServer: false,
    timeout: 60_000,
    env: {
      VITE_USE_MOCKS: "true",
    },
  },
});
