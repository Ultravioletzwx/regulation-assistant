<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import {
  Check,
  CircleAlert,
  LoaderCircle,
  MessageCircleQuestion,
  Pencil,
  RotateCcw,
  X,
} from 'lucide-vue-next'

const props = defineProps({
  item: Object,
  question: Object,
  busy: Boolean,
  editing: Boolean,
  error: String,
  canRetry: Boolean,
  conflict: Boolean,
})
const emit = defineEmits([
  'approve',
  'save',
  'undo',
  'edit',
  'cancel',
  'retry',
  'reload',
  'question',
  'dirty',
  'notice',
])
const drawer = ref(null)
const opened = ref(false)
const reason = ref('')
const note = ref('')
const original = ref('')
const localError = ref('')
const questionBase = ref(null)
const reasons = {
  interpretation: '解读结论存疑',
  numeric: '数值或单位有误',
  pairing: '新旧条款对应不正确',
  evidence: '证据不足',
  other: '其他问题',
}
const dirty = computed(
  () =>
    opened.value &&
    JSON.stringify([reason.value, note.value]) !== original.value
)
watch(dirty, (value) => emit('dirty', value))
function date(value) {
  return value
    ? new Date(value).toLocaleString('zh-CN', {
        timeZone: 'Asia/Shanghai',
        hour12: false,
      })
    : '时间未记录'
}
async function openQuestion() {
  reason.value =
    props.question?.reason === 'legacy' ? '' : props.question?.reason || ''
  note.value = props.question?.note || ''
  questionBase.value = props.question
    ? { id: props.question.id, revision: props.question.revision }
    : null
  original.value = JSON.stringify([reason.value, note.value])
  localError.value = ''
  opened.value = true
  await nextTick()
  drawer.value.showModal()
}
function closeQuestion(force = false) {
  if (props.busy) return
  if (dirty.value && !force) {
    localError.value = '疑问尚未提交。可以继续填写，或点击放弃修改。'
    return
  }
  opened.value = false
  drawer.value?.close()
}
function finishQuestion() {
  original.value = JSON.stringify([reason.value, note.value])
  closeQuestion(true)
}
function rebaseQuestion() {
  questionBase.value = props.question
    ? { id: props.question.id, revision: props.question.revision }
    : null
}
function chooseReason(key) {
  reason.value = key
  localError.value = ''
}
function sendQuestion() {
  if (!reason.value || (reason.value === 'other' && !note.value.trim())) {
    localError.value = reason.value
      ? '请用一句话描述需要核对的问题。'
      : '请选择一项疑问原因。'
    return
  }
  localError.value = ''
  emit('question', {
    action: 'upsert',
    reason: reason.value,
    note: note.value,
    ...(questionBase.value
      ? {
          question_id: questionBase.value.id,
          question_revision: questionBase.value.revision,
        }
      : {}),
  })
}
defineExpose({ openQuestion, finishQuestion, rebaseQuestion })
</script>

<template>
  <section class="review-controls" aria-label="本条审核操作">
    <div class="save-feedback" role="status" aria-live="polite">
      <template v-if="!error && item.last_saved_at"
        ><Check
          v-if="item.status === 'approved'"
          :size="15"
        /><MessageCircleQuestion
          v-else-if="item.status === 'needs_edit'"
          :size="15"
        />
        {{
          item.status === 'approved'
            ? '已确认并保存'
            : item.status === 'needs_edit'
              ? '疑问已记录'
              : '审核记录已保存'
        }}
      </template>
    </div>
    <div v-if="error && !opened" class="action-error" role="alert">
      <CircleAlert :size="17" />
      <div>
        {{ error }}
        <button
          v-if="canRetry"
          class="text-button"
          :disabled="busy"
          @click="emit('retry')"
        >
          重试保存
        </button>
        <button
          v-if="conflict"
          class="text-button"
          :disabled="busy"
          @click="emit('reload')"
        >
          重新加载并核对
        </button>
      </div>
    </div>
    <footer class="reviewbar">
      <div class="review-state">
        <strong
          :class="{
            good: item.status === 'approved',
            amber: item.status === 'needs_edit',
          }"
          >{{
            item.status === 'approved'
              ? '已确认'
              : item.status === 'needs_edit'
                ? '有疑问'
                : '未审核'
          }}</strong
        >
        <button
          v-if="item.status === 'approved'"
          class="text-button"
          :disabled="busy"
          @click="emit('undo')"
        >
          <RotateCcw :size="13" />撤销确认</button
        ><small v-else>本条解读的审核状态</small>
        <small v-if="item.last_saved_at"
          >上次保存：{{ date(item.last_saved_at) }}</small
        >
      </div>
      <div class="review-actions">
        <button
          v-if="editing"
          class="button quiet"
          :disabled="busy"
          @click="emit('cancel')"
        >
          取消修改
        </button>
        <button
          v-else
          class="button quiet"
          :disabled="busy"
          @click="emit('edit')"
        >
          <Pencil :size="15" />修改解读
        </button>
        <button
          v-if="editing"
          class="button secondary"
          :disabled="busy || canRetry"
          @click="emit('save')"
        >
          保存修改
        </button>
        <button
          v-else
          class="button secondary"
          :disabled="busy || canRetry"
          @click="openQuestion"
        >
          <MessageCircleQuestion :size="16" />{{
            question ? '补充疑问' : '提出疑问'
          }}
        </button>
        <button
          class="button primary"
          :disabled="
            busy || canRetry || (item.status === 'approved' && !editing)
          "
          @click="emit('approve')"
        >
          <LoaderCircle v-if="busy" class="spin" :size="16" /><Check
            v-else
            :size="16"
          />
          {{
            busy
              ? '正在保存…'
              : editing
                ? '保存并确认'
                : item.status === 'approved'
                  ? '已确认'
                  : question
                    ? '确认并关闭疑问'
                    : '确认解读'
          }}
        </button>
      </div>
    </footer>
  </section>
  <dialog
    ref="drawer"
    class="side-dialog"
    aria-label="提出疑问"
    @cancel.prevent="closeQuestion()"
    @click.self="closeQuestion()"
  >
    <form v-if="opened" class="drawer-content" @submit.prevent="sendQuestion">
      <header class="drawer-header">
        <div>
          <h2>{{ question ? '补充这项疑问' : '这项解读哪里需要核对？' }}</h2>
          <p>{{ item.title }}</p>
        </div>
        <button
          type="button"
          class="icon-button"
          aria-label="关闭疑问面板"
          :disabled="busy"
          @click="closeQuestion()"
        >
          <X :size="21" />
        </button>
      </header>
      <div class="drawer-body">
        <p class="muted">选择最接近的原因即可，补充说明选填。</p>
        <div class="reason-options">
          <button
            v-for="(label, key) in reasons"
            :key="key"
            type="button"
            :class="{ chosen: reason === key }"
            :aria-pressed="reason === key"
            :disabled="busy || canRetry"
            @click="chooseReason(key)"
          >
            {{ label }}
          </button>
        </div>
        <label for="question-note">补充说明 <small>（选填）</small></label
        ><textarea
          id="question-note"
          v-model="note"
          :disabled="busy || canRetry"
          maxlength="1800"
          rows="5"
          placeholder="例如：请核对总质量包含的部件范围。"
        />
        <p v-if="localError" class="form-error" role="alert">
          {{ localError }}
          <button
            v-if="dirty"
            type="button"
            class="text-button"
            @click="closeQuestion(true)"
          >
            放弃修改
          </button>
        </p>
        <div v-if="error" class="action-error" role="alert">
          <CircleAlert :size="17" />
          <div>
            {{ error
            }}<button
              v-if="canRetry"
              type="button"
              class="text-button"
              :disabled="busy"
              @click="emit('retry')"
            >
              重试保存</button
            ><button
              v-if="conflict"
              type="button"
              class="text-button"
              :disabled="busy"
              @click="emit('reload')"
            >
              重新加载并核对
            </button>
          </div>
        </div>
      </div>
      <footer class="drawer-footer">
        <small>记录后可继续审核其他事项</small
        ><button
          class="button primary"
          type="submit"
          :disabled="busy || canRetry"
        >
          <LoaderCircle v-if="busy" :size="16" class="spin" />{{
            busy ? '正在保存…' : '记录疑问'
          }}
        </button>
      </footer>
    </form>
  </dialog>
</template>
