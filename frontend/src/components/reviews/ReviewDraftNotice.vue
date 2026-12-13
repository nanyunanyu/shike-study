<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import GlassModal from '@/components/ui/GlassModal.vue'
import type { ReviewDraft } from '@/composables/useReviewDraft'
import { moodMeta } from '@/constants/study'
import { notify } from '@/stores/ui'

const props = defineProps<{
  drafts: ReviewDraft[]
  recovery?: ReviewDraft
  selected: string
  today: string
  busy: boolean
}>()
defineEmits<{ restore: []; remove: [date: string] }>()

const open = ref(false)
const confirming = ref(false)
const chosen = ref('')
const preview = ref<HTMLTextAreaElement>()
const available = computed(() => props.drafts.filter(d => d.date < props.today || d === props.recovery))
const current = computed(() => available.value.find(d => d.date === chosen.value) ?? available.value[0])
const canRestore = computed(() => !!current.value && current.value === props.recovery)
const text = computed(() => {
  if (!current.value) return ''
  const { date, review } = current.value
  return [
    date + ' 每日复盘',
    review.mood && '今日状态：' + moodMeta(review.mood)?.label,
    review.focus_score && '专注度：' + review.focus_score + ' / 5',
    ...review.effective.filter(Boolean).map(item => '学习收获：' + item),
    review.issues.length && '今日阻力：' + review.issues.join('、'),
    review.other,
    ...review.priorities.filter(Boolean).map(item => '明日优先：' + item),
    review.adjustment && '明日策略：' + review.adjustment,
    review.reflection && '今日随笔：' + review.reflection,
  ].filter(Boolean).join('\n')
})

watch([() => props.selected, () => props.recovery, () => props.today], () => {
  open.value = false
  chosen.value = props.selected
}, { immediate: true })
watch([open, current], () => { confirming.value = false })

async function copy() {
  try {
    await navigator.clipboard.writeText(text.value)
    notify('已复制复盘草稿')
  } catch {
    preview.value?.select()
    notify('请手动复制已选中的复盘内容', true)
  }
}
</script>

<template>
  <div v-if="current" class="draft-notice glass-card">
    <span role="status">{{ current.date }} 有未提交的复盘草稿{{ canRestore ? '' : '，历史草稿仅供查看和复制' }}</span>
    <button type="button" class="btn tinted sm" @click="open = true">
      查看草稿{{ available.length > 1 ? ' (' + available.length + ')' : '' }}
    </button>
    <GlassModal v-model="open" title="本地复盘草稿" :busy="busy">
      <div class="form-stack">
        <select v-if="available.length > 1" :value="current.date" aria-label="草稿日期"
          @change="chosen = ($event.target as HTMLSelectElement).value">
          <option v-for="entry in available" :key="entry.date" :value="entry.date">{{ entry.date }}</option>
        </select>
        <textarea ref="preview" :value="text" readonly rows="9" aria-label="复盘草稿内容" />
        <p v-if="confirming" class="muted">确定删除 {{ current.date }} 的本地草稿？此操作无法撤销。</p>
        <p v-else class="muted">
          草稿仅在此浏览器保留 30 天。{{ canRestore ? '恢复后可继续编辑，点击保存才会更新手账。' : '历史记录只读，可复制草稿内容。' }}
        </p>
        <div v-if="confirming" class="dialog-actions">
          <button type="button" class="btn secondary" @click="confirming = false">取消</button>
          <button type="button" class="btn danger" :disabled="busy" @click="$emit('remove', current.date); open = false">确认删除</button>
        </div>
        <div v-else class="dialog-actions">
          <button type="button" class="btn ghost push-left" :disabled="busy" @click="confirming = true">删除草稿</button>
          <button type="button" class="btn secondary" @click="copy">复制内容</button>
          <button v-if="canRestore" type="button" class="btn primary" :disabled="busy" @click="$emit('restore'); open = false">恢复草稿</button>
        </div>
      </div>
    </GlassModal>
  </div>
</template>

<style scoped>
.draft-notice {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 12px 16px;
  margin-bottom: 16px;
  font-size: 13px;
}
</style>
