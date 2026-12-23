// End-to-end tests for Fossils Studio. `npm run test:e2e` starts its own API and UI on separate ports
// (so a dev server you have running is left alone), builds the UI first, and saves a screenshot of
// each view in workspace/screenshots/ (gitignored).
import { existsSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig, devices } from '@playwright/test'

const here = path.dirname(fileURLToPath(import.meta.url))
const repoRoot = path.resolve(here, '../..')
const venvPython = path.join(repoRoot, '.venv', 'bin', 'python')
const python = process.env.PYTHON ?? (existsSync(venvPython) ? venvPython : 'python3')
const apiPort = Number(process.env.E2E_API_PORT ?? 8765)
const uiPort = Number(process.env.E2E_UI_PORT ?? 4174)

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  reporter: [['list']],
  outputDir: path.join(repoRoot, 'workspace', 'e2e', 'test-results'),
  use: {
    baseURL: `http://localhost:${uiPort}`,
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } }],
  webServer: [
    {
      // The API, with a throwaway signing secret and its own workspace (the demo audit log stays clean).
      command: `"${python}" -m studio.api.main --port ${apiPort}`,
      cwd: repoRoot,
      url: `http://127.0.0.1:${apiPort}/openapi.json`,
      reuseExistingServer: false,
      timeout: 60_000,
      env: {
        STUDIO_JWT_SECRET: 'e2e-only-signing-secret-not-for-real-use-0123456789',
        WORKSPACE_DIR: path.join(repoRoot, 'workspace', 'e2e'),
      },
    },
    {
      // The built UI, passing /api calls on to the API above.
      command: `npm run build && npx vite preview --port ${uiPort} --strictPort`,
      cwd: here,
      url: `http://localhost:${uiPort}`,
      reuseExistingServer: false,
      timeout: 120_000,
      env: { STUDIO_API_URL: `http://127.0.0.1:${apiPort}` },
    },
  ],
})
