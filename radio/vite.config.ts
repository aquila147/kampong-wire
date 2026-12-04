import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import react from '@vitejs/plugin-react'
import { build as esbuild } from 'esbuild'
import type { Connect, Plugin } from 'vite'
import { defineConfig } from 'vitest/config'

// The response object passed to connect middleware. Derived from Vite's own
// middleware signature so it stays correct without naming http types directly.
type ServerResponse = Parameters<Connect.NextHandleFunction>[1]

/**
 * A fallback programme used when `public/mock-programme.json` is not present.
 * Mirrors the shape the radio app expects from `GET /api/programme`.
 */
const inlineMockProgramme = {
  id: 'mock-programme',
  scheduledTime: '08:00:00+08:00',
  audioUrl: '/mock-audio.m4a',
  metadata: { duration: 180, language: 'cantonese' },
}

/** Write a JSON response with the given status code. */
function sendJson(
  res: ServerResponse,
  statusCode: number,
  body: unknown,
): void {
  res.statusCode = statusCode
  res.setHeader('Content-Type', 'application/json')
  res.end(JSON.stringify(body))
}

/**
 * Dev-only mock API so the radio app can run locally without a real backend.
 *
 * Intercepts `/api/*` requests on the Vite dev middleware:
 *   - GET  /api/programme  -> mock programme JSON (from public/ or inline)
 *   - POST /api/checkin    -> { success: true }
 *   - POST /api/heartbeat  -> { success: true }
 *   - POST /api/talkback   -> { success: true }
 *   - anything else /api/* -> 404 JSON
 * Non-/api requests are passed through to Vite via `next()`.
 */
function mockApiPlugin(): Plugin {
  return {
    name: 'kampong-wire-mock-api',
    configureServer(server) {
      const handle: Connect.NextHandleFunction = (req, res, next) => {
        const url = req.url ?? ''
        if (!url.startsWith('/api/')) {
          next()
          return
        }

        const method = (req.method ?? 'GET').toUpperCase()
        // Strip any query string so route matching stays simple.
        const path = url.split('?')[0]

        if (method === 'GET' && path === '/api/programme') {
          sendProgramme(server.config.root, res)
          return
        }

        if (
          method === 'POST' &&
          (path === '/api/checkin' ||
            path === '/api/heartbeat' ||
            path === '/api/talkback')
        ) {
          sendJson(res, 200, { success: true })
          return
        }

        sendJson(res, 404, { error: 'Not found' })
      }

      server.middlewares.use(handle)
    },
  }
}

/**
 * Respond to `GET /api/programme` with the mock programme. Prefers
 * `public/mock-programme.json` when readable, otherwise the inline fallback.
 */
function sendProgramme(root: string, res: ServerResponse): void {
  try {
    const file = resolve(root, 'public/mock-programme.json')
    const programme = JSON.parse(readFileSync(file, 'utf-8'))
    sendJson(res, 200, programme)
  } catch {
    sendJson(res, 200, inlineMockProgramme)
  }
}

/**
 * Emit the service worker to the build output root as `serviceWorker.js`.
 *
 * `src/serviceWorker.ts` is not part of the app's import graph, so Vite's
 * normal bundling never touches it. `main.tsx` registers `/serviceWorker.js`,
 * which must be served from the root with a stable (unhashed) name so the
 * browser can scope it to the whole origin. This plugin bundles the worker
 * once per production build and writes it next to `index.html`.
 */
function serviceWorkerPlugin(): Plugin {
  return {
    name: 'kampong-wire-service-worker',
    apply: 'build',
    async writeBundle(options) {
      const outDir = options.dir ?? resolve(process.cwd(), 'dist')
      await esbuild({
        entryPoints: [resolve(__dirname, 'src/serviceWorker.ts')],
        outfile: resolve(outDir, 'serviceWorker.js'),
        bundle: true,
        format: 'iife',
        target: 'es2022',
        minify: true,
      })
    },
  }
}

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [react(), mockApiPlugin(), serviceWorkerPlugin()],

  server: {
    port: 5173,
    allowedHosts: true,
  },

  test: {
    // Vitest configuration
    environment: 'jsdom',
    globals: true,
    setupFiles: [],
    // Pin the timezone so time-zone-sensitive logic (SGT/UTC conversions in
    // timeService + schedulerService) is deterministic across machines.
    env: {
      TZ: 'UTC',
    },
    include: ['src/**/*.test.ts', 'src/**/*.test.tsx'],
    coverage: {
      provider: 'v8',
      reporter: ['text', 'json', 'html'],
      include: ['src/**/*.ts', 'src/**/*.tsx'],
      exclude: ['src/main.tsx', 'src/vite-env.d.ts'],
    },
  },
})
