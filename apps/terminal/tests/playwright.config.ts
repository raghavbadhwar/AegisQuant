import { defineConfig, devices } from "@playwright/test";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const baseURL = "http://127.0.0.1:8766";
const state = mkdtempSync(join(tmpdir(), "aegis-terminal-test-"));
const executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH;

process.once("exit", () => rmSync(state, { recursive: true, force: true }));

export default defineConfig({
  testDir: ".",
  testMatch: "*.spec.ts",
  forbidOnly: Boolean(process.env.CI),
  timeout: 45_000,
  use: {
    ...devices["Desktop Chrome"],
    baseURL,
    launchOptions: executablePath ? { executablePath } : undefined,
    trace: "retain-on-failure",
  },
  webServer: {
    command: "uv run --locked --extra lab --extra dashboard --extra terminal python apps/terminal/tests/start_test_server.py",
    cwd: fileURLToPath(new URL("../../../", import.meta.url)),
    env: { AEGIS_TERMINAL_STATE: state, AEGIS_TERMINAL_PORT: "8766" },
    url: baseURL,
    reuseExistingServer: false,
    timeout: 120_000,
  },
});
