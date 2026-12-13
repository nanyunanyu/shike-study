// @vitest-environment jsdom
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import App from '@/App.vue'
import { fetchMe } from '@/api/auth'
import { fetchMessageStatusApi } from '@/api/messages'
import { fetchTimerApi, postTimerStartApi } from '@/api/timer'
import { DEFAULT_PREFERENCES } from '@/constants/theme'
import { clearSession, setSession, today } from '@/stores/session'
import { startTimer, syncTimer, tickClock, timer, timerReady, timerSyncRetryDelay } from '@/stores/timer'
import type { Session, TimerResponse } from '@/types'

vi.hoisted(() => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {} }))
})
vi.mock('@/api/auth', () => ({ fetchMe: vi.fn() }))
vi.mock('@/api/messages', () => ({ fetchMessageStatusApi: vi.fn() }))
vi.mock('@/api/timer', () => ({ fetchTimerApi: vi.fn(), postTimerStartApi: vi.fn() }))
vi.mock('@/api/stats', () => ({ fetchTodaySummary: async () => ({ today: '2026-12-13', focus_seconds: 0 }) }))

const date = '2026-12-13'
const readTimer = vi.mocked(fetchTimerApi)
const readMessages = vi.mocked(fetchMessageStatusApi)
let app: VueWrapper | undefined
let hidden = false

function account(username: string): Session {
  return {
    csrf: username, today: date, timezone: 'Asia/Shanghai', preferences: DEFAULT_PREFERENCES,
    user: { id: username === 'alice' ? 1 : 2, username, role: 'user', active: true, must_change: false },
  }
}

function response(id?: string): TimerResponse {
  return {
    today: date, now: 1000,
    timer: id ? {
      id, date, revision: 0, mode: 'stopwatch', stage: 'focus', task: null,
      elapsed: 0, running_since: 1000, started_at: 1000, duration: null, auto_break: false, break_seconds: 0,
    } : null,
  }
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  hidden = false
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden)
  vi.mocked(fetchMe).mockResolvedValue(account('alice'))
  readTimer.mockResolvedValue(response())
  readMessages.mockResolvedValue({ unread: 0, pending: false })
})

afterEach(() => {
  app?.unmount()
  app = undefined
  clearSession()
  vi.restoreAllMocks()
  vi.resetAllMocks()
  vi.useRealTimers()
})

async function mountApp() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/', name: 'today', component: { render: () => null } }],
  })
  await router.push('/')
  app = mount(App, {
    global: {
      plugins: [router],
      stubs: {
        AppSidebar: true, MobileTopBar: true, MobileDock: true, FloatingClock: true,
        CheckInCelebration: true, StudioToast: true, PageSkeleton: true, MessageFloatNotice: true,
      },
    },
  })
  await flushPromises()
  expect(timerReady.value).toBe(true)
  expect(readMessages).toHaveBeenCalled()
  readTimer.mockClear()
  readMessages.mockClear()
}

async function visibility(value: boolean) {
  hidden = value
  document.dispatchEvent(new Event('visibilitychange'))
  await flushPromises()
}

it('polls idle timers at 60s, running timers at 12s and messages independently at 30s', async () => {
  await mountApp()
  readTimer.mockResolvedValueOnce(response('running'))
  await vi.advanceTimersByTimeAsync(29_999)
  expect(readMessages).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(1)
  expect(readMessages).toHaveBeenCalledOnce()
  await vi.advanceTimersByTimeAsync(29_999)
  expect(readTimer).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(1)
  expect(readMessages).toHaveBeenCalledTimes(2)
  expect(readTimer).toHaveBeenCalledOnce()
  expect(timer.value?.id).toBe('running')
  await vi.advanceTimersByTimeAsync(11_999)
  expect(readTimer).toHaveBeenCalledOnce()
  await vi.advanceTimersByTimeAsync(1)
  expect(readTimer).toHaveBeenCalledTimes(2)
  expect(timer.value).toBeNull()
  await vi.advanceTimersByTimeAsync(59_999)
  expect(readTimer).toHaveBeenCalledTimes(2)
  await vi.advanceTimersByTimeAsync(1)
  expect(readTimer).toHaveBeenCalledTimes(3)
})

it('stops periodic requests while hidden and resumes immediately with a single schedule', async () => {
  readTimer.mockResolvedValue(response('running'))
  await mountApp()
  await vi.advanceTimersByTimeAsync(5000)
  await visibility(true)
  await vi.advanceTimersByTimeAsync(180_000)
  expect(readTimer).not.toHaveBeenCalled()
  expect(readMessages).not.toHaveBeenCalled()
  await visibility(false)
  expect(readTimer).toHaveBeenCalledOnce()
  expect(readMessages).toHaveBeenCalledOnce()
  await vi.advanceTimersByTimeAsync(30_000)
  expect(readTimer).toHaveBeenCalledTimes(3)
  expect(readMessages).toHaveBeenCalledTimes(2)
})

it('backs off failed timer polls to 120s and restores the active cadence on success', async () => {
  readTimer.mockResolvedValue(response('running'))
  await mountApp()
  readTimer.mockRejectedValue(new Error('offline'))
  await vi.advanceTimersByTimeAsync(12_000)
  let count = 1
  const delays = [12_000, 24_000, 48_000, 96_000, 120_000, 120_000]
  for (const delay of delays) {
    expect(timerSyncRetryDelay()).toBe(delay)
    await vi.advanceTimersByTimeAsync(delay - 1)
    expect(await syncTimer()).toBe('skipped')
    expect(readTimer).toHaveBeenCalledTimes(count)
    if (count === delays.length) readTimer.mockResolvedValue(response('running'))
    await vi.advanceTimersByTimeAsync(1)
    expect(readTimer).toHaveBeenCalledTimes(++count)
  }
  expect(timerSyncRetryDelay()).toBe(0)
  await vi.advanceTimersByTimeAsync(12_000)
  expect(readTimer).toHaveBeenCalledTimes(count + 1)
})

it('switches the idle schedule to 12s immediately after a local start', async () => {
  await mountApp()
  readTimer.mockResolvedValue(response('local'))
  vi.mocked(postTimerStartApi).mockResolvedValue(response('local'))
  await startTimer('stopwatch', null)
  await flushPromises()
  expect(timer.value?.id).toBe('local')
  expect(readTimer).toHaveBeenCalledOnce()
  readTimer.mockClear()
  await vi.advanceTimersByTimeAsync(11_999)
  expect(readTimer).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(1)
  expect(readTimer).toHaveBeenCalledOnce()
})

it('ignores a late response after the next account has already synced', async () => {
  let resolveOld!: (value: TimerResponse) => void
  const old = new Promise<TimerResponse>(resolve => { resolveOld = resolve })
  readTimer.mockReturnValueOnce(old).mockResolvedValueOnce(response('bob-timer'))
  setSession(account('alice'))
  const alice = syncTimer()
  setSession(account('bob'))
  expect(await syncTimer()).toBe('ok')
  expect(timer.value?.id).toBe('bob-timer')
  resolveOld({ ...response('alice-timer'), today: '2026-12-12' })
  expect(await alice).toBe('skipped')
  expect(timer.value?.id).toBe('bob-timer')
  expect(today.value).toBe(date)
  expect(readTimer).toHaveBeenCalledTimes(2)
})

it('does not settle an expired countdown in a hidden tab', async () => {
  readTimer.mockResolvedValue(response('countdown'))
  await mountApp()
  const countdown: TimerResponse = {
    today: date, now: 1000,
    timer: {
      id: 'countdown', date, revision: 0, mode: 'countdown', stage: 'focus', task: null,
      elapsed: 59, running_since: 1000, started_at: 1000, duration: 60, auto_break: false, break_seconds: 0,
    },
  }
  timer.value = countdown.timer
  readTimer.mockClear()
  hidden = true
  await vi.advanceTimersByTimeAsync(5000)
  tickClock()
  expect(readTimer).not.toHaveBeenCalled()

  await visibility(false)
  expect(readTimer).toHaveBeenCalledOnce()
})

it('keeps the new account read locked when an old queued read fails', async () => {
  let rejectOld!: (error: Error) => void
  let resolveNew!: (value: TimerResponse) => void
  readTimer
    .mockReturnValueOnce(new Promise((_, reject) => { rejectOld = reject }))
    .mockReturnValueOnce(new Promise(resolve => { resolveNew = resolve }))
  setSession(account('alice'))
  const alice = syncTimer()
  expect(await syncTimer(true)).toBe('skipped')
  setSession(account('bob'))
  const bob = syncTimer()
  rejectOld(new Error('offline'))
  await alice
  expect(timerSyncRetryDelay()).toBe(0)
  expect(await syncTimer()).toBe('skipped')
  expect(readTimer).toHaveBeenCalledTimes(2)
  resolveNew(response('bob-timer'))
  expect(await bob).toBe('ok')
  expect(timer.value?.id).toBe('bob-timer')
  expect(readTimer).toHaveBeenCalledTimes(2)
})
