// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { clearSession, setSession, session, today } from '../src/stores/session'
import type { Session, Timer, TimerActionResult, TimerResponse } from '../src/types'

vi.hoisted(() => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {} }))
})

const timerApi = vi.hoisted(() => ({
  fetch: vi.fn<() => Promise<TimerResponse>>(),
  action: vi.fn<(payload: { id: string; revision: number; action: string }) => Promise<TimerActionResult>>(),
}))

vi.mock('../src/api/timer', () => ({
  fetchTimerApi: timerApi.fetch,
  postTimerStartApi: vi.fn(),
  postTimerActionApi: timerApi.action,
}))
vi.mock('../src/api/days', () => ({ fetchDay: vi.fn() }))
vi.mock('../src/stores/ui', () => ({ notify: vi.fn() }))

import { notify } from '../src/stores/ui'
import { actTimer, finishTimer, syncTimer, timer as timerState } from '../src/stores/timer'

const focusTimer: Timer = {
  id: 'focus-1', date: '2026-12-13', revision: 3, mode: 'stopwatch', stage: 'focus', task: null,
  elapsed: 0, running_since: 1_000, started_at: 1_000, duration: null, auto_break: false, break_seconds: 0,
}
const snapshot: TimerResponse = { timer: focusTimer, now: 1_000, today: focusTimer.date }

function login(csrf = 'csrf-a') {
  setSession({
    csrf,
    today: focusTimer.date,
    timezone: 'Asia/Shanghai',
    user: { id: 1, username: 'alice', role: 'user', active: true, must_change: false },
    preferences: {
      appearance: 'light', palette: 'mint', focus_minutes: 25, break_minutes: 5,
      daily_focus_goal_minutes: 60, soundscape: 'none', soundscape_volume: 0,
    },
  } as Session)
}

afterEach(() => {
  clearSession()
  vi.useRealTimers()
  vi.clearAllMocks()
})

describe('timer synchronization and action results', () => {
  it('shows a multi-device conflict and applies the server revision', async () => {
    login()
    timerState.value = focusTimer
    timerApi.action.mockResolvedValue({
      timer: { ...focusTimer, revision: 4, running_since: null }, now: 2_000,
      today: focusTimer.date, applied: false, recorded: false, reason: 'version_conflict',
    })
    timerApi.fetch.mockResolvedValue({
      timer: { ...focusTimer, revision: 4, running_since: null }, now: 2_000, today: focusTimer.date,
    })

    await expect(actTimer('finish')).resolves.toBe(false)

    expect(timerState.value?.revision).toBe(4)
    expect(notify).toHaveBeenCalledWith('计时状态已在其他设备更新')
    expect(session.value?.user.username).toBe('alice')
  })

  it('reports focus as recorded only when the server confirms a new record', async () => {
    login()
    timerState.value = focusTimer
    timerApi.action.mockResolvedValue({
      timer: null, now: 61_000, today: focusTimer.date, applied: false, recorded: false,
      reason: 'already_finished',
    })
    timerApi.fetch.mockResolvedValue({ timer: null, now: 61_000, today: focusTimer.date })

    await finishTimer()

    expect(notify).not.toHaveBeenCalledWith('专注已记录')
    expect(notify).toHaveBeenCalledWith('计时已结束，已同步最新状态')
  })

  it('backs off timer polling after a network failure and resumes after the delay', async () => {
    vi.useFakeTimers()
    login()
    timerApi.fetch.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(snapshot)

    await expect(syncTimer()).resolves.toBe('failed')
    await vi.advanceTimersByTimeAsync(11_999)
    await expect(syncTimer()).resolves.toBe('skipped')
    expect(timerApi.fetch).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(1)
    await expect(syncTimer()).resolves.toBe('ok')
    expect(timerApi.fetch).toHaveBeenCalledTimes(2)
    expect(today.value).toBe(focusTimer.date)
  })

  it('queues an explicit state refresh behind an older in-flight read', async () => {
    login()
    let resolveOld!: (value: TimerResponse) => void
    timerApi.fetch
      .mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve }))
      .mockResolvedValueOnce({ timer: null, now: 2_000, today: focusTimer.date })

    const oldRead = syncTimer()
    await Promise.resolve()
    await expect(syncTimer(true)).resolves.toBe('skipped')
    resolveOld(snapshot)
    await oldRead
    await new Promise(resolve => window.setTimeout(resolve, 0))

    expect(timerApi.fetch).toHaveBeenCalledTimes(2)
    expect(timerState.value).toBeNull()
  })
})\n