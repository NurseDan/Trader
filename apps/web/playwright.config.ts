import { defineConfig, devices } from "@playwright/test";

const python = process.env.DQ_TEST_PYTHON ?? "python";
const quote = (value: string) => `'${value.replaceAll("'", "'\\''")}'`;
export default defineConfig({
  testDir: "./tests",
  timeout: 45_000,
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: "list",
  use: {
    baseURL: "http://127.0.0.1:8765",
    ...devices["Desktop Chrome"],
    launchOptions: process.env.DQ_CHROMIUM_PATH ? { executablePath: process.env.DQ_CHROMIUM_PATH } : {},
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
  webServer: {
    command: `${quote(python)} ../../scripts/dev/browser_test_server.py --test-only --port 8765 --static-dir ./dist`,
    url: "http://127.0.0.1:8765/api/health",
    reuseExistingServer: false,
    timeout: 30_000,
  },
});
