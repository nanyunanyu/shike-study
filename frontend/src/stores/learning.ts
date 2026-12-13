import { ref, shallowRef, watch } from 'vue'
import { fetchTodaySummary } from '@/api/stats'
import type { TodaySummary } from '@/types'

export const today = ref('')
export const todayFocusSeconds = ref(0)
export const learningRevision = ref(0)
let summaryGeneration = 0
let summaryKey = ''
let pendingSummaryKey = ''
let pendingSummary: Promise<void> | null = null
let pendingSummaryController: AbortController | null = null

export const todaySummary = shallowRef<TodaySummary | null>(null)

function invalidateSummary() {
  summaryGeneration++
  pendingSummaryController?.abort()
  pendingSummaryController = null
  summaryKey = ''
  pendingSummaryKey = ''
  pendingSummary = null
  todaySummary.value = null
}

watch([today, learningRevision], invalidateSummary, { flush: 'sync' })

export function resetLearning() {
  invalidateSummary()
  today.value = ''
  todayFocusSeconds.value = 0
  learningRevision.value = 0
}

export function refreshSummary(force = false): Promise<void> {
  const day = today.value
  if (!day) return Promise.resolve()
  const generation = summaryGeneration
  const revision = learningRevision.value
  const key = `${generation}:${day}:${revision}`
  if (pendingSummary && pendingSummaryKey === key) return pendingSummary
  if (!force && summaryKey === key && todaySummary.value?.today === day) return Promise.resolve()

  pendingSummaryKey = key
  const controller = new AbortController()
  pendingSummaryController = controller
  const request = fetchTodaySummary(controller.signal)
    .then(result => {
      if (
        generation === summaryGeneration &&
        revision === learningRevision.value &&
        day === today.value &&
        result.today === day
      ) {
        todaySummary.value = result
        todayFocusSeconds.value = result.focus_seconds
        summaryKey = key
      }
    })
    .catch(() => {
      // Keep the last known learning values until the next sync.
    })
    .finally(() => {
      if (pendingSummaryController === controller) {
        pendingSummary = null
        pendingSummaryKey = ''
        pendingSummaryController = null
      }
    })
  pendingSummary = request
  return request
}
