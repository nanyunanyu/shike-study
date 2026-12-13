import { computed, ref, watchEffect, type Ref } from 'vue'
import { DEFAULT_PREFERENCES } from '@/constants/theme'
import type { Session } from '@/types'

export function useAppearance(session: Ref<Session | null>) {
  const preferences = computed(() => session.value?.preferences ?? DEFAULT_PREFERENCES)
  const preferredDark = window.matchMedia('(prefers-color-scheme: dark)')
  const osDark = ref(preferredDark.matches)
  preferredDark.addEventListener('change', event => {
    osDark.value = event.matches
  })

  const dark = computed(
    () => preferences.value.appearance === 'dark' || (preferences.value.appearance === 'system' && osDark.value),
  )

  watchEffect(() => {
    document.documentElement.dataset.appearance = dark.value ? 'dark' : 'light'
    document.documentElement.dataset.palette = preferences.value.palette
    document.documentElement.style.colorScheme = dark.value ? 'dark' : 'light'
    const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')
    if (meta) meta.content = dark.value ? '#0b0e14' : '#f4f6fa'
  })
  return { preferences, dark }
}
