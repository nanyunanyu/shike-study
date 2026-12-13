// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { fetchDay, saveDayReviewApi } from '@/api/days'
import { fetchTodaySummary } from '@/api/stats'
import { DEFAULT_PREFERENCES } from '@/constants/theme'
import { bumpLearningRevision, clearSession, setSession, today } from '@/stores/session'
import { refreshSummary, todaySummary } from '@/stores/learning'
import type { Day } from '@/types'
import Today from '@/views/Today.vue'

vi.hoisted(() => {
  // Node 25 can expose an unconfigured localStorage ahead of jsdom's.
  vi.stubGlobal('localStorage', jsdom.window.localStorage)
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {} }))
})
vi.mock('@/api/days', () => ({ fetchDay: vi.fn(), saveDayReviewApi: vi.fn() }))
vi.mock('@/api/plan', () => ({ fetchPlan: async () => ({ categories: [] }) }))
vi.mock('@/api/stats', () => ({ fetchStatistics: async () => ({ streak: 0 }), fetchTodaySummary: vi.fn() }))

const date = '2026-12-13'
const yesterday = '2026-12-12'
const key = 'shike:review-draft:v1:1:alice:' + date
let page: VueWrapper

function login(id = 1, username = 'alice') {
  setSession({
    user: { id, username, role: 'user', active: true, must_change: false },
    today: date, timezone: 'Asia/Shanghai', csrf: username, preferences: DEFAULT_PREFERENCES,
  })
}

function day(value: string): Day {
  return {
    date: value, today: today.value, exists: true, editable: value === today.value,
    tasks: [], checked_at: null, focus: [], focus_seconds: 0,
    review: {
      effective: [''], priorities: [''], issues: [], other: '', adjustment: '',
      mood: null, focus_score: null, reflection: 'server',
    },
  }
}

function summary(value = date, focusSeconds = 123) {
  return {
    today: value,
    focus_seconds: focusSeconds,
    streak: 4,
    categories: [{ id: 'math', name: '数学', archived: false, builtin: true }],
    pinned_milestones: [],
  }
}

async function showToday() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: Today },
      { path: '/reviews', name: 'reviews', component: { template: '<p>手账</p>' } },
    ],
  })
  await router.push('/')
  page = mount(RouterView, {
    global: {
      plugins: [router],
      stubs: {
        teleport: true, TodayHero: true, TodayFocusCard: true, TimelineBoard: true,
        TimeOverrideModal: true, AdhocTaskModal: true, ShareCardModal: true,
      },
    },
  })
  await flushPromises()
  return router
}

const reflection = () => page.get<HTMLTextAreaElement>('.review-form textarea[rows="3"]')
const picker = () => page.get<HTMLInputElement>('input[type="date"]')
async function click(label: string) {
  const btn = page.findAll('button').find(button => button.text().includes(label))
  expect(btn, label).toBeDefined()
  await btn!.trigger('click')
  await flushPromises()
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  login()
  vi.mocked(fetchDay).mockImplementation(async value => day(value))
  vi.mocked(fetchTodaySummary).mockImplementation(async () => summary())
  vi.mocked(saveDayReviewApi).mockImplementation(async (value, review) => ({ ...day(value), review }))
})
afterEach(() => {
  page?.unmount()
  clearSession()
  vi.restoreAllMocks()
  vi.clearAllMocks()
  vi.useRealTimers()
  localStorage.clear()
})

it('debounces nested edits and model replacements, then clears the draft on save', async () => {
  await showToday()
  await reflection().setValue('local')
  vi.advanceTimersByTime(700)
  await page.get('.mood-chip').trigger('click')
  vi.advanceTimersByTime(799)
  expect(localStorage.getItem(key)).toBeNull()
  vi.advanceTimersByTime(1)
  expect(JSON.parse(localStorage.getItem(key)!).review).toMatchObject({ reflection: 'local', mood: 'great' })
  await page.get('.review-form').trigger('submit')
  await flushPromises()
  expect(saveDayReviewApi).toHaveBeenCalledOnce()
  expect(localStorage.getItem(key)).toBeNull()
})

it('flushes on unload and requires confirmation to restore over a server review', async () => {
  await showToday()
  await reflection().setValue('resume me')
  const event = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(event)
  expect(event.defaultPrevented).toBe(true)
  expect(localStorage.getItem(key)).toContain('resume me')
  page.unmount()
  await showToday()
  expect(reflection().element.value).toBe('server')
  await click('查看草稿')
  await click('恢复草稿')
  expect(reflection().element.value).toBe('resume me')
  expect(saveDayReviewApi).not.toHaveBeenCalled()
})

it('flushes under the original account on logout and isolates both id and username', async () => {
  await showToday()
  await reflection().setValue('private')
  clearSession()
  login(1, 'bob')
  await flushPromises()
  expect(localStorage.getItem(key)).toContain('private')
  expect(page.text()).not.toContain('查看草稿')
  expect(reflection().element.value).toBe('server')
  login(2, 'alice')
  await flushPromises()
  expect(page.text()).not.toContain('查看草稿')
  login()
  await flushPromises()
  await click('查看草稿')
  await click('恢复草稿')
  expect(reflection().element.value).toBe('private')
})

it('cancels a date change, retains the draft on save failure and leaves on success', async () => {
  await showToday()
  await reflection().setValue('pending')
  await picker().setValue(yesterday)
  expect(localStorage.getItem(key)).toContain('pending')
  await click('取消')
  expect(picker().element.value).toBe(date)
  await page.get('[aria-label="前一天"]').trigger('click')
  vi.mocked(saveDayReviewApi).mockRejectedValueOnce(new Error('offline'))
  await click('保存并离开')
  expect(picker().element.value).toBe(date)
  expect(localStorage.getItem(key)).toContain('pending')
  await click('保存并离开')
  expect(picker().element.value).toBe(yesterday)
  expect(localStorage.getItem(key)).toBeNull()
})

it('keeps the draft on route leave and restores only after user action', async () => {
  const router = await showToday()
  await reflection().setValue('route')
  const leave = router.push('/reviews')
  await flushPromises()
  expect(localStorage.getItem(key)).toContain('route')
  await click('保留草稿离开')
  await leave
  expect(router.currentRoute.value.name).toBe('reviews')
  await router.push('/')
  await flushPromises()
  expect(reflection().element.value).toBe('server')
  await click('查看草稿')
  await click('删除草稿')
  await click('确认删除')
  expect(localStorage.getItem(key)).toBeNull()
  expect(reflection().element.readOnly).toBe(false)
})

it('retains a read-only, copyable draft across midnight without modifying history', async () => {
  const writeText = vi.fn().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
  await showToday()
  await reflection().setValue('late note')
  today.value = '2026-12-14'
  await flushPromises()
  expect(picker().element.value).toBe(today.value)
  expect(localStorage.getItem(key)).toContain('late note')
  expect(reflection().element.value).toBe('server')
  await click('查看草稿')
  expect(page.text()).not.toContain('恢复草稿')
  await click('复制内容')
  expect(writeText).toHaveBeenCalledWith(expect.stringContaining('late note'))
  await page.get('[aria-label="关闭窗口"]').trigger('click')
  await picker().setValue(date)
  await flushPromises()
  expect(reflection().element.readOnly).toBe(true)
  expect(saveDayReviewApi).not.toHaveBeenCalled()
})

it('blocks unsafe navigation when storage fails and still allows saving to the server', async () => {
  await showToday()
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('full') })
  await reflection().setValue('keep me')
  await picker().setValue(yesterday)
  await click('保留草稿离开')
  expect(page.text()).toContain('草稿仅在当前页面可用')
  expect(picker().element.value).toBe(date)
  expect(reflection().element.value).toBe('keep me')
  await click('保存并离开')
  expect(picker().element.value).toBe(yesterday)
})

it('expires 30-day-old drafts and ignores malformed data', async () => {
  const savedAt = Date.now() - 30 * 86400000
  localStorage.setItem(key, JSON.stringify({ savedAt, review: day(date).review }))
  localStorage.setItem(key.replace(date, yesterday), '{')
  await showToday()
  expect(localStorage.getItem(key)).toBeNull()
  expect(page.text()).not.toContain('查看草稿')
  expect(reflection().element.readOnly).toBe(false)
})

it('loads one shared summary for Today and only fetches the day when the date changes', async () => {
  await showToday()
  expect(fetchTodaySummary).toHaveBeenCalledOnce()
  expect(todaySummary.value).toMatchObject({ today: date, focus_seconds: 123, streak: 4 })
  expect(fetchDay).toHaveBeenCalledTimes(1)

  await picker().setValue(yesterday)
  await flushPromises()

  expect(fetchTodaySummary).toHaveBeenCalledOnce()
  expect(fetchDay).toHaveBeenCalledTimes(2)
  expect(vi.mocked(fetchDay).mock.calls[1]?.[0]).toBe(yesterday)
})

it('coalesces summary refreshes and invalidates on learning revisions', async () => {
  login()
  vi.mocked(fetchTodaySummary).mockResolvedValue(summary())
  const initial = refreshSummary()
  const sameCycle = refreshSummary()
  expect(fetchTodaySummary).toHaveBeenCalledOnce()
  await Promise.all([initial, sameCycle])
  await refreshSummary()
  expect(fetchTodaySummary).toHaveBeenCalledOnce()

  bumpLearningRevision()
  await refreshSummary()
  expect(fetchTodaySummary).toHaveBeenCalledTimes(2)
})

it('discards an older account summary response after an account switch', async () => {
  let resolveAlice!: (value: ReturnType<typeof summary>) => void
  let resolveBob!: (value: ReturnType<typeof summary>) => void
  vi.mocked(fetchTodaySummary)
    .mockImplementationOnce(() => new Promise(resolve => { resolveAlice = resolve }))
    .mockImplementationOnce(() => new Promise(resolve => { resolveBob = resolve }))

  login(1, 'alice')
  const aliceRequest = refreshSummary()
  clearSession()
  login(2, 'bob')
  const bobRequest = refreshSummary()
  resolveBob(summary(date, 900))
  await bobRequest
  resolveAlice(summary(date, 100))
  await aliceRequest

  expect(todaySummary.value?.focus_seconds).toBe(900)
})

it('refreshes summary for a new session and a changed server date', async () => {
  login(1, 'alice')
  await refreshSummary()
  expect(fetchTodaySummary).toHaveBeenCalledTimes(1)

  login(2, 'bob')
  vi.mocked(fetchTodaySummary).mockResolvedValue(summary(date, 456))
  await refreshSummary()
  expect(fetchTodaySummary).toHaveBeenCalledTimes(2)

  today.value = '2026-12-14'
  vi.mocked(fetchTodaySummary).mockResolvedValue(summary('2026-12-14', 789))
  await refreshSummary()
  expect(todaySummary.value).toMatchObject({ today: '2026-12-14', focus_seconds: 789 })
})
