import { defineConfig } from '@playwright/test'

// No live-stack project. Refuse to reuse a listener that did not come from this run.
const origin = 'http://127.0.0.1:41731'
export default defineConfig({
  testDir: 'e2e',
  timeout: 30_000,
  retries: 0,
  webServer: {
    command: 'node node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port 41731 --strictPort',
    url: origin,
    reuseExistingServer: false,
    timeout: 60_000,
  },
  projects: [
    {
      name: 'mock',
      testMatch: 'console.mock.spec.ts',
      use: { browserName: 'chromium', baseURL: origin, serviceWorkers: 'block',
        launchOptions: { args: ['--disable-background-networking'] } },
    },
  ],
})
