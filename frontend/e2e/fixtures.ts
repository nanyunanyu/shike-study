import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createServer as createHttpServer } from 'node:http'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test as base, expect } from '@playwright/test'
import { createServer, type ViteDevServer } from 'vite'

export { expect }

// Each worker owns both loopback listeners. Never reuse a developer's running app.
export const test = base.extend<{}, { origin: string }>({
  origin: [async ({}, use) => {
    const root = fileURLToPath(new URL('../', import.meta.url))
    const backend = fileURLToPath(new URL('../../backend/', import.meta.url))
    const python = process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python'
    const child = spawn(join(backend, python), ['-B', 'tests/e2e_server.py'], {
      cwd: backend,
      stdio: ['pipe', 'pipe', 'inherit'],
      env: Object.fromEntries(Object.entries(process.env).filter(([key]) => !/^(STUDY_|VITE_|UVICORN_)/i.test(key))),
    })
    const exited = once(child, 'close')
    const frontend = createHttpServer()
    let vite: ViteDevServer | undefined
    try {
      const [chunk] = await Promise.race([
        once(child.stdout, 'data', { signal: AbortSignal.timeout(30_000) }),
        exited.then(([code]) => { throw new Error('E2E backend exited during startup: ' + code) }),
      ])
      const port = Number(chunk.toString().trim())
      if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('Invalid E2E backend port')
      const target = 'http://127.0.0.1:' + port
      await expect.poll(async () => {
        try {
          const response = await fetch(target + '/api/status')
          return response.ok && (await response.json()).initialized
        } catch {
          return false
        }
      }).toBe(true)
      vite = await createServer({
        root,
        envFile: false,
        envDir: false,
        envPrefix: 'SHIKE_TEST_PUBLIC_',
        logLevel: 'warn',
        server: {
          middlewareMode: true, hmr: false,
          proxy: { '/api': { target, changeOrigin: false } },
        },
      })
      // Vite falls back to its development port for port 0. Let Node bind instead.
      frontend.on('request', vite.middlewares)
      frontend.listen(0, '127.0.0.1')
      await once(frontend, 'listening')
      const address = frontend.address()
      if (!address || typeof address === 'string') throw new Error('Missing E2E frontend port')
      await use('http://127.0.0.1:' + address.port)
    } finally {
      frontend.close()
      frontend.closeAllConnections()
      child.stdin.end()
      await vite?.close()
      const [code] = await exited
      if (code !== 0) throw new Error('E2E backend exited with code ' + code)
    }
  }, { scope: 'worker', timeout: 60_000 }],
  baseURL: async ({ origin }, use) => use(origin),
})
