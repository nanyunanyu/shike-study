import { ref } from 'vue'

export const today = ref('')
export const todayFocusSeconds = ref(0)
export const learningRevision = ref(0)

export function resetLearning() {
  today.value = ''
  todayFocusSeconds.value = 0
  learningRevision.value = 0
}
