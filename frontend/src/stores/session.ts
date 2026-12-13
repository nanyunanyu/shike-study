import { ref } from 'vue'
import { configureApiAuth } from '@/api/client'
import { useAppearance } from './preferences'
import { learningRevision, resetLearning, today, todayFocusSeconds } from './learning'
export { learningRevision, today, todayFocusSeconds }
import type { Preferences, Session } from '@/types'

export const session = ref<Session | null>(null)
export const { preferences, dark } = useAppearance(session)
export const sessionEpoch = ref(0)

export function setSession(value: Session) {
  if (session.value?.csrf !== value.csrf) {
    resetLearning()
    sessionEpoch.value++
  }
  session.value = value
  today.value = value.today
}

export function clearSession() {
  sessionEpoch.value++
  session.value = null
  resetLearning()
}

export function updatePreferences(value: Preferences) {
  if (session.value) session.value.preferences = value
}

export function bumpLearningRevision() {
  learningRevision.value++
}

configureApiAuth({
  onUncertainWrite: bumpLearningRevision,
  onWrite: path => {
    if (/^\/(?:plan|categories|days(?:\/|$)|milestones(?:\/|$)|backup(?:\/|$))/.test(path)) {
      bumpLearningRevision()
    }
  },
  getCsrf: () => session.value?.csrf,
  onUnauthorized: csrf => {
    if (session.value?.csrf === csrf) clearSession()
  },
})
