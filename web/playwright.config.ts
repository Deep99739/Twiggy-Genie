import { defineConfig, devices } from "@playwright/test";

// The UI tests run the real app: uvicorn on PORT against the migrated test database,
// serving the freshly built web/dist (`npm run test:ui` builds first). The server is
// started by tests/serve.py, which reads TEST_DATABASE_URL itself and never prints it.
const PORT = Number(process.env.UI_TEST_PORT ?? 8770);
// Sign-ups are limited per address. Runs on different ports (UI_TEST_PORT) share one test
// database, so each is given an address of its own and they can go side by side.
const CLIENT_IP = `10.0.0.${PORT % 250}`;
const BASE_URL = `http://127.0.0.1:${PORT}`;

export default defineConfig({
  testDir: "tests",
  testMatch: "**/*.spec.ts",
  outputDir: "test-results",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  // Any test may have to wait for the next minute to sign up.
  timeout: 120_000,
  reporter: [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]],
  use: {
    baseURL: BASE_URL,
    extraHTTPHeaders: { "X-Forwarded-For": CLIENT_IP },
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: "uv run --frozen python web/tests/serve.py",
    cwd: "..",
    url: `${BASE_URL}/api/health`,
    env: { UI_TEST_PORT: String(PORT) },
    reuseExistingServer: false,
    timeout: 120_000,
    stdout: "pipe",
    stderr: "pipe",
  },
});
