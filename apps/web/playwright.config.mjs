import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./tests/browser",
  testMatch: "**/*.spec.mjs",
  fullyParallel: false,
  workers: 1,
  timeout: 60_000,
  use: {
    baseURL: "http://127.0.0.1:3101",
    headless: true,
    channel: "chromium",
    trace: "retain-on-failure",
  },
  webServer: [
    {
      command: "node tests/browser/fixture-server.mjs",
      url: "http://127.0.0.1:3199/healthz",
      reuseExistingServer: false,
      timeout: 30_000,
    },
    {
      command: "node node_modules/next/dist/bin/next dev --hostname 127.0.0.1 --port 3101",
      url: "http://127.0.0.1:3101",
      reuseExistingServer: false,
      timeout: 90_000,
      env: {
        NEXT_PUBLIC_SUPABASE_URL: "http://127.0.0.1:3199",
        NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_browser_fixture",
        NEXT_PUBLIC_API_BASE_URL: "http://127.0.0.1:3199",
        NEXT_PUBLIC_APP_URL: "http://127.0.0.1:3101",
      },
    },
  ],
});
