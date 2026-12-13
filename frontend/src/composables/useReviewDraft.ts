import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch, type Ref } from 'vue'
import { MOODS } from '@/constants/study'
import { session, today } from '@/stores/session'
import type { Day, Review } from '@/types'

const retention = 30 * 24 * 60 * 60 * 1000

export interface ReviewDraft {
  date: string
  savedAt: number
  review: Review
}

function readDraft(date: string, raw: string): ReviewDraft | null {
  try {
    const { savedAt, review } = JSON.parse(raw)
    if (!Number.isFinite(savedAt) || !review) return null
    const lists = [review.effective, review.issues, review.priorities]
    if (!lists.every(list => Array.isArray(list) && list.every(item => typeof item === 'string'))) return null
    if (![review.other, review.adjustment, review.reflection].every(item => typeof item === 'string')) return null
    if (review.mood !== null && !MOODS.some(item => item.id === review.mood)) return null
    if (![null, 1, 2, 3, 4, 5].includes(review.focus_score)) return null
    return { date, savedAt, review }
  } catch {
    return null
  }
}

export function useReviewDraft(day: Ref<Day | null>) {
  const account = computed(() => {
    const user = session.value?.user
    return user ? `shike:review-draft:v1:${user.id}:${user.username}:` : ''
  })
  const review = ref<Review | null>(null)
  const drafts = shallowRef<ReviewDraft[]>([])
  const storageError = ref('')
  const pending = ref(false)
  const baseline = ref('')
  const serialized = computed(() => JSON.stringify(review.value))
  const dirty = computed(() => !!review.value && serialized.value !== baseline.value)
  const recovery = computed(() => !dirty.value && day.value?.editable && day.value.date === today.value
    ? drafts.value.find(item => item.date === day.value?.date)
    : undefined)
  let timer = 0
  let resetting = false
  // Logout can clear the session before Today unmounts.
  let owner = ''

  function refreshDrafts() {
    const entries: ReviewDraft[] = []
    storageError.value = ''
    try {
      if (!owner) return
      for (let i = localStorage.length - 1; i >= 0; i--) {
        const key = localStorage.key(i)
        if (!key?.startsWith(owner)) continue
        const date = key.slice(owner.length)
        if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) continue
        const entry = readDraft(date, localStorage.getItem(key) ?? '')
        if (!entry) continue
        if (Date.now() - entry.savedAt >= retention) localStorage.removeItem(key)
        else entries.push(entry)
      }
    } catch {
      storageError.value = '无法读取本地草稿，请及时保存复盘。'
    } finally {
      drafts.value = entries.sort((a, b) => b.date.localeCompare(a.date))
    }
  }

  function removeDraft(date: string) {
    try {
      localStorage.removeItem(owner + date)
      drafts.value = drafts.value.filter(item => item.date !== date)
      storageError.value = ''
      return true
    } catch {
      storageError.value = '无法删除本地草稿，请检查浏览器存储设置。'
      return false
    }
  }

  function flush() {
    window.clearTimeout(timer)
    if (!pending.value || !dirty.value) return true
    if (!day.value || !owner) return false
    const date = day.value.date
    const entry: ReviewDraft = { date, savedAt: Date.now(), review: JSON.parse(serialized.value) }
    // Keep a readable copy across midnight even when the browser refuses storage.
    drafts.value = [entry, ...drafts.value.filter(item => item.date !== date)]
    try {
      localStorage.setItem(owner + date, JSON.stringify(entry))
      storageError.value = ''
      pending.value = false
      return true
    } catch {
      storageError.value = '草稿仅在当前页面可用，请保存复盘或复制内容后再离开。'
      return false
    }
  }

  function reset(value: Review | null) {
    window.clearTimeout(timer)
    pending.value = false
    resetting = true
    baseline.value = JSON.stringify(value)
    review.value = value && JSON.parse(baseline.value)
    resetting = false
  }

  function restore() {
    const entry = recovery.value
    if (!entry) return
    review.value = structuredClone(entry.review)
    if (!dirty.value) removeDraft(entry.date)
  }

  watch(account, next => {
    flush()
    reset(null)
    owner = next
    refreshDrafts()
  }, { immediate: true, flush: 'sync' })

  // ReviewCard emits replacements and also edits nested fields in place.
  watch(serialized, () => {
    if (resetting || !day.value?.editable || day.value.date !== today.value) return
    window.clearTimeout(timer)
    pending.value = dirty.value
    if (dirty.value) timer = window.setTimeout(flush, 800)
    else removeDraft(day.value.date)
  }, { flush: 'sync' })

  function onVisibility() {
    if (document.hidden) flush()
  }

  onMounted(() => {
    window.addEventListener('beforeunload', flush)
    window.addEventListener('pagehide', flush)
    document.addEventListener('visibilitychange', onVisibility)
  })
  onBeforeUnmount(() => {
    flush()
    window.removeEventListener('beforeunload', flush)
    window.removeEventListener('pagehide', flush)
    document.removeEventListener('visibilitychange', onVisibility)
  })

  return { account, review, dirty, pending, drafts, recovery, storageError, reset, flush, removeDraft, restore }
}
