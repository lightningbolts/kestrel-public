// The main user journeys, in Playwright (K-1140). Layout and single-fix checks stay in
// apps/web/test; this package only walks a reader through the product from start to finish.
//
// It uses the Google Chrome already on the CI runners and the archbox, so nothing downloads a
// browser. setup.ts makes the database, the stand-in for Click's Auth server, and the app server.
import { existsSync } from "node:fs";
import { defineConfig, devices } from "playwright/test";

// Never the desktop's Wayland display: given one, headless Chrome on the CI machine draws no frames,
// and every click waits for one until it times out (K-1087).
delete process.env.WAYLAND_DISPLAY;

const chrome = [process.env.CHROME_PATH, "/opt/google/chrome/chrome", "/usr/bin/google-chrome", "/usr/bin/chromium"].find(
  (p) => p && existsSync(p),
);
const launchOptions = chrome ? { executablePath: chrome } : { channel: "chrome" };

export default defineConfig({
  testDir: "./journeys",
  testMatch: /.*\.ts$/,
  globalSetup: "./setup.ts",
  // Two at a time: up to six CI jobs share the host.
  workers: 2,
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  // A journey that fails once fails the run: a retry would hide a real race.
  retries: 0,
  timeout: 60_000,
  expect: { timeout: 15_000 },
  reporter: [["list"]],
  outputDir: "./test-results",
  use: { launchOptions, trace: "retain-on-failure", screenshot: "only-on-failure" },
  projects: [
    { name: "desktop", testIgnore: /phone/, use: { ...devices["Desktop Chrome"], channel: undefined, viewport: { width: 1440, height: 900 } } },
    { name: "phone", testMatch: /phone/, use: { ...devices["Pixel 7"], channel: undefined } },
  ],
});
