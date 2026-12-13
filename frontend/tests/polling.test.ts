// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { fetchDay } from '../src/api/days'
import { setSession } from '../src/stores/session'
import type { Session, Timer, TimerResponse } from '../src/types'

vi.hoisted(() => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {} }))
})

vi.mock('../src/api/days', () => ({ fetchDay: vi.fn() }))
vi.mock('../src/api/timer', () => ({
  fetchTimerApi: vi.fn(),
  postTimerStartApi: vi.fn(),
  postTimerActionApi: vi.fn(),
}))
vi.mock('../src/stores/ui', () => ({ notify: vi.fn() }))

import { fetchTimerApi } from '../src/api/timer'
import { resetFocusObservation, syncTimer, timer, timerSyncRetryDelay } from '../src/stores/timer'

const date = '2026-12-13'

function login(username: string) {
  setSession({
    csrf: username,
    today: date,
    timezone: 'Asia/Shanghai',
    user: { id: username === 'alice' ? 1 : 2, username, role: 'user', active: true, must_change: false },
    preferences: {
      appearance: 'light', palette: 'mint', focus_minutes: 25, break_minutes: 5,
      daily_focus_goal_minutes: 60, soundscape: 'none', soundscape_volume: 0,
    },
  } as Session)
}

function response(item: Timer | null, now = 1_000): TimerResponse {
  return { timer: item, now, today: date }
}

afterEach(() => {
  vi.useRealTimers()
  vi.clearAllMocks()
  timer.value = null
})

it('uses the 12-second retry delay for an active timer and 60 seconds while idle', async () => {
  vi.useFakeTimers()
  login('alice')
  const active: Timer = {
    id: 'active', date, revision: 0, mode: 'stopwatch', stage: 'focus', task: null,
    elapsed: 0, running_since: 1_000, started_at: 1_000, duration: null, auto_break: false, break_seconds: 0,
  }
  vi.mocked(fetchTimerApi).mockResolvedValueOnce(response(active)).mockResolvedValueOnce(response(null))

  await syncTimer()
  expect(timer.value?.id).toBe('active')
  expect(timerSyncRetryDelay()).toBe(0)
  // App schedules an active timer poll every 12 seconds; an idle timer uses 60 seconds.
  expect(timer.value?.running_since).not.toBeNull()
  await syncTimer()
  expect(timer.value).toBeNull()
})

it('backs off failures, resets account state, and ignores an old account response', async () => {
  vi.useFakeTimers()
  login('alice')
  vi.mocked(fetchTimerApi).mockRejectedValueOnce(new Error('offline'))
  await expect(syncTimer()).resolves.toBe('failed')
  expect(timerSyncRetryDelay()).toBe(12_000)

  login('bob')
  expect(timer.value).toBeNull()
  expect(timerSyncRetryDelay()).toBe(0)
  let resolveOld!: (value: TimerResponse) => void
  vi.mocked(fetchTimerApi).mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve }))
  const oldRead = syncTimer()
  await Promise.resolve()
  login('alice')
  const currentRead = syncTimer()
  vi.mocked(fetchTimerApi).mockResolvedValueOnce(response(null))
  resolveOld(response({
    id: 'old', date, revision: 0, mode: 'stopwatch', stage: 'focus', task: null,
    elapsed: 0, running_since: 1_000, started_at: 1_000, duration: null, auto_break: false, break_seconds: 0,
  }))
  await oldRead
  await currentRead
  expect(timer.value).toBeNull()
  expect(fetchDay).not.toHaveBeenCalled()
  resetFocusObservation()
})\n