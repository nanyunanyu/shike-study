// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { api, configureApiAuth } from '../src/api/client'

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  configureApiAuth({ getCsrf: () => undefined, onUnauthorized: vi.fn() })
})

it('shares concurrent reads but isolates accounts and invalidates reads after writes', async () => {
  let account = 'first'
  configureApiAuth({ getCsrf: () => account, onUnauthorized: vi.fn() })
  const fetch = vi.fn(async () => Response.json({ ok: true }))
  vi.stubGlobal('fetch', fetch)
  const first = api('/plan')
  expect(first).toBe(api('/plan'))
  account = 'second'
  const next = api('/plan')
  await expect(first).rejects.toMatchObject({ kind: 'cancelled' })
  await next
  expect(fetch).toHaveBeenCalledTimes(2)
  const old = api('/plan')
  await Promise.all([api('/plan', 'PUT', {}), api('/plan'), old])
  expect(fetch).toHaveBeenCalledTimes(5)
})

it('cancels an individual read without aborting a shared request or marking a write uncertain', async () => {
  const controller = new AbortController()
  const uncertain = vi.fn()
  let requestSignal: AbortSignal | null | undefined
  const fetch = vi.fn((_input: RequestInfo | URL, init: RequestInit) => new Promise((_, reject) => {
    requestSignal = init.signal
    requestSignal?.addEventListener('abort', () => reject(new Error('aborted')))
  }))
  vi.stubGlobal('fetch', fetch)
  configureApiAuth({ getCsrf: () => 'account-a', onUnauthorized: vi.fn(), onUncertainWrite: uncertain })

  const cancelled = api('/plan', 'GET', undefined, controller.signal)
  controller.abort()

  await expect(cancelled).rejects.toMatchObject({ kind: 'cancelled' })
  expect(requestSignal?.aborted).toBe(true)
  expect(uncertain).not.toHaveBeenCalled()
})

it('notifies learning state after a confirmed learning-data write', async () => {
  const onWrite = vi.fn()
  vi.stubGlobal('fetch', async () => Response.json({ ok: true }))
  configureApiAuth({ getCsrf: () => 'account-a', onUnauthorized: vi.fn(), onWrite })

  await expect(api('/plan', 'PUT', {})).resolves.toEqual({ ok: true })

  expect(onWrite).toHaveBeenCalledWith('/plan')
})

it('refreshes learning state when a server error leaves a write outcome uncertain', async () => {
  const uncertain = vi.fn()
  vi.stubGlobal('fetch', async () => Response.json({ detail: 'internal' }, { status: 500 }))
  configureApiAuth({ getCsrf: () => 'account-a', onUnauthorized: vi.fn(), onUncertainWrite: uncertain })

  await expect(api('/days/2026-12-13/review', 'PUT', {})).rejects.toMatchObject({ status: 500 })

  expect(uncertain).toHaveBeenCalledWith('/days/2026-12-13/review')
})

it.each([['/plan', 'GET', 15000], ['/plan', 'PUT', 20000], ['/backup', 'PUT', 120000]] as const)(
  'bounds %s %s and releases pending requests', async (path, method, timeout) => {
    vi.useFakeTimers()
    const fetch = vi.fn((_, init) => new Promise((_, reject) => {
      init.signal.addEventListener('abort', () => reject(new Error()))
    }))
    vi.stubGlobal('fetch', fetch)
    const uncertain = vi.fn()
    configureApiAuth({ getCsrf: () => 'a', onUnauthorized: vi.fn(), onUncertainWrite: uncertain })
    const result = expect(api(path, method)).rejects.toMatchObject({ kind: 'timeout' })
    await vi.advanceTimersByTimeAsync(timeout)
    await result
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(uncertain).toHaveBeenCalledTimes(method === 'GET' ? 0 : 1)
    vi.stubGlobal('fetch', async () => Response.json({ ok: true }))
    await expect(api(path)).resolves.toEqual({ ok: true })
  },
)
