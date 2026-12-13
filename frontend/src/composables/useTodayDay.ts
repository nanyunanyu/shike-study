import { computed, ref, watch } from 'vue'
import {
  addAdhocTaskApi,
  checkInDayApi,
  deleteAdhocTaskApi,
  fetchDay,
  saveDayReviewApi,
  toggleTaskDoneApi,
  undoCheckInDayApi,
  updateAdhocTaskApi,
  updateTaskTimesApi,
} from '@/api/days'
import { useReviewDraft } from '@/composables/useReviewDraft'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { refreshSummary, todaySummary } from '@/stores/learning'
import { learningRevision, preferences, sessionEpoch, today, todayFocusSeconds } from '@/stores/session'
import { notify } from '@/stores/ui'
import type { AdhocTaskPayload, Category, Day, DayTask, Milestone, Times } from '@/types'
import { shiftDate } from '@/utils/date'

export function useTodayDay() {
  const selected = ref(today.value)
  const day = ref<Day | null>(null)
  const error = ref('')
  const busy = ref(false)
  const draft = useReviewDraft(day)
  const { review, dirty: reviewDirty } = draft
  const pendingDate = ref('')
  const { leaveOpen, resolveLeave } = useUnsavedGuard(reviewDirty, () => {
    pendingDate.value = ''
    draft.flush()
  })
  const confirmOpen = computed(() => leaveOpen.value || !!pendingDate.value)
  const categories = ref<Category[]>([])
  const pinnedMilestones = ref<Milestone[]>([])
  const currentStreak = ref(0)

  let serial = 0

  function applySummary() {
    const value = todaySummary.value
    if (!value || value.today !== today.value) return
    categories.value = value.categories
    pinnedMilestones.value = value.pinned_milestones
    currentStreak.value = value.streak
    todayFocusSeconds.value = value.focus_seconds
  }

  const total = computed(() => day.value?.tasks.length ?? 0)
  const complete = computed(() => day.value?.tasks.filter(t => t.done).length ?? 0)
  const rate = computed(() => (total.value ? complete.value / total.value : 0))
  const percent = computed(() => Math.round(rate.value * 100))
  const goalSeconds = computed(() => Math.max(60, preferences.value.daily_focus_goal_minutes * 60))
  const focusRatio = computed(() => Math.min(1, (day.value?.focus_seconds ?? 0) / goalSeconds.value))
  const nextTask = computed(() => day.value?.tasks.find(t => !t.done))
  const activeCategories = computed(() => categories.value.filter(c => !c.archived))

  function applyDay(value: Day, resetReview = false) {
    day.value = value
    if (value.date === today.value) todayFocusSeconds.value = value.focus_seconds
    if (resetReview || !reviewDirty.value) draft.reset(value.review)
  }

  async function loadMeta() {
    const epoch = sessionEpoch.value
    try {
      await refreshSummary()
      const summary = todaySummary.value
      if (!summary || epoch !== sessionEpoch.value || summary.today !== today.value) return
      applySummary()
    } catch {
      /* non-blocking */
    }
  }

  watch(todaySummary, applySummary, { immediate: true })

  async function load(reset = false) {
    const sequence = ++serial
    const epoch = sessionEpoch.value
    error.value = ''
    if (reset) {
      day.value = null
      draft.reset(null)
    }
    if (!selected.value || !draft.account.value) return
    try {
      const result = await fetchDay(selected.value)
      if (sequence === serial && epoch === sessionEpoch.value) applyDay(result, reset)
    } catch (e) {
      if (sequence === serial && epoch === sessionEpoch.value) error.value = (e as Error).message
    }
  }

  watch(
    [selected, draft.account],
    (values, oldValues) => {
      const account = values[1]
      const previousAccount = oldValues?.[1]
      cancelLeave()
      void load(true)
      if (account && account !== previousAccount) void loadMeta()
    },
    { immediate: true, flush: 'sync' },
  )

  watch(today, (value, old) => {
    if (selected.value === old || !selected.value) {
      draft.flush()
      selected.value = value
    }
  })

  watch(learningRevision, () => {
    if (!busy.value) {
      void load()
      void loadMeta()
    }
  })

  async function runDayMutation(action: (dateStr: string) => Promise<Day>, message?: string, resetReview = false) {
    if (busy.value || !day.value?.editable || day.value.date !== today.value) return false
    const dateStr = selected.value
    const epoch = sessionEpoch.value
    const sequence = ++serial
    busy.value = true
    try {
      const result = await action(dateStr)
      if (epoch !== sessionEpoch.value) return false
      if (resetReview) draft.removeDraft(dateStr)
      if (selected.value === dateStr && sequence === serial) applyDay(result, resetReview)
      if (message) notify(message)
      return true
    } catch (e) {
      if (epoch === sessionEpoch.value) {
        notify((e as Error).message, true)
        // A timed-out write may have committed. Read the authoritative day while
        // preserving any locally edited review.
        void load()
        void loadMeta()
      }
      return false
    } finally {
      busy.value = false
    }
  }

  async function toggleTask(task: DayTask, onChecked?: (id: string) => void) {
    if (busy.value || !day.value?.editable) return
    const prev = task.done
    task.done = !prev
    if (task.done) onChecked?.(task.id)
    const ok = await runDayMutation(dateStr => toggleTaskDoneApi(dateStr, task.id, !prev))
    if (!ok) task.done = prev
  }

  async function toggleCheckIn() {
    if (busy.value || !day.value?.editable) return null
    const undo = !!day.value.checked_at
    const ok = await runDayMutation(
      dateStr => (undo ? undoCheckInDayApi(dateStr) : checkInDayApi(dateStr)),
      undo ? '已取消今日打卡' : '今日打卡成功，继续保持节奏！',
    )
    if (!ok) return null
    void loadMeta()
    return undo ? 'undone' : 'checked'
  }

  function saveTimes(taskId: string, times: Times | null) {
    return runDayMutation(
      dateStr => updateTaskTimesApi(dateStr, taskId, times),
      times === null ? '已恢复原时段' : '已调整当天时段',
    )
  }

  function saveAdhoc(payload: AdhocTaskPayload, editingId: string | null) {
    return runDayMutation(
      dateStr => (editingId ? updateAdhocTaskApi(dateStr, editingId, payload) : addAdhocTaskApi(dateStr, payload)),
      editingId ? '临时任务已更新' : '已添加今日临时任务',
    )
  }

  function removeAdhoc(task: DayTask) {
    return runDayMutation(dateStr => deleteAdhocTaskApi(dateStr, task.id), '已移除临时任务')
  }

  function saveReview() {
    if (!review.value || draft.recovery.value) return Promise.resolve(false)
    draft.flush()
    const currentReview = review.value
    return runDayMutation(dateStr => saveDayReviewApi(dateStr, currentReview), '复盘已保存，已收录至复盘手账', true)
  }

  function moveDate(offset: number) {
    selectDate(shiftDate(selected.value, offset))
  }

  function selectDate(value: string) {
    if (!value || value === selected.value || value > today.value || confirmOpen.value) return
    if (!reviewDirty.value) {
      selected.value = value
      return
    }
    draft.flush()
    pendingDate.value = value
  }

  function cancelLeave() {
    pendingDate.value = ''
    resolveLeave(false)
  }

  async function confirmLeave(save: boolean) {
    if (busy.value || !confirmOpen.value) return
    if (save ? !(await saveReview()) : !draft.flush()) return
    if (pendingDate.value) selected.value = pendingDate.value
    else resolveLeave(true)
  }

  return {
    selected,
    day,
    error,
    busy,
    review,
    reviewDirty,
    draft,
    confirmOpen,
    cancelLeave,
    confirmLeave,
    selectDate,
    categories,
    activeCategories,
    pinnedMilestones,
    currentStreak,
    total,
    complete,
    rate,
    percent,
    focusRatio,
    nextTask,
    load,
    toggleTask,
    toggleCheckIn,
    saveTimes,
    saveAdhoc,
    removeAdhoc,
    saveReview,
    moveDate,
  }
}
