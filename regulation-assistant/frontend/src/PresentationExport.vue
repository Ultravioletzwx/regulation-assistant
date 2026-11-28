<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { Download, FileSliders, LoaderCircle, X } from 'lucide-vue-next'
const props = defineProps({ task: Object, result: Object })
const dialog = ref(null), busy = ref(false), error = ref(''), scope = ref('confirmed')
const includeEvidence = ref(true), includeEditorial = ref(false), selected = ref([])
const names = { barrier: '壁障与碰撞条件', occupants: '假人及乘员布置', measurement: '测量与数据采集', rating: '评价方法与限值', procedure: '试前准备与试后检查', references: '技术附件与引用' }
const statuses = { approved: '已确认', pending: '待审核', needs_edit: '有疑问' }
const rows = computed(() => (props.result.conclusions || []).map(row => ({ ...row, ...row.reviewed_fields })))
const eligible = computed(() => rows.value.filter(row => (scope.value === 'draft' || row.status === 'approved') &&
  (includeEditorial.value || row.classification !== 'editorial')))
const included = computed(() => eligible.value.filter(row => selected.value.includes(row.id)))
const questionCount = computed(() => (props.result.questions || []).filter(q => q.status === 'open' && included.value.some(row => row.id === q.conclusion_id)).length)
function chooseAll() { selected.value = eligible.value.map(row => row.id) }
watch([scope, includeEditorial], chooseAll)
async function open() { error.value = ''; chooseAll(); await nextTick(); dialog.value.showModal() }
function close() { if (!busy.value) dialog.value.close() }
async function download() {
  if (busy.value || !included.value.length) return
  busy.value = true; error.value = ''
  const body = { run_id: props.result.run_id, scope: scope.value, conclusion_ids: included.value.map(row => row.id),
    revisions: Object.fromEntries(included.value.map(row => [row.id, row.revision])),
    include_evidence: includeEvidence.value, include_editorial: includeEditorial.value }
  try {
    const response = await fetch(`/api/tasks/${props.task.id}/interpretation/presentation`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    if (!response.ok) { const payload = await response.json().catch(() => ({})); throw new Error(payload.detail || 'PPT 生成未完成，请重试。') }
    const blob = await response.blob(), url = URL.createObjectURL(blob), link = document.createElement('a')
    link.href = url; link.download = scope.value === 'confirmed' ? '法规解读_已确认项.pptx' : '法规解读_送审草稿.pptx'
    link.click(); setTimeout(() => URL.revokeObjectURL(url), 60000)
  } catch (failure) { error.value = failure.message || '连接中断，可以重试；审核记录不受影响。' }
  finally { busy.value = false }
}
defineExpose({ open })
</script>

<template>
  <dialog ref="dialog" class="side-dialog" aria-label="导出送审 PPT" @cancel.prevent="close">
    <div class="drawer-content presentation-export">
      <header class="drawer-header"><div><h2>导出送审 PPT</h2><p>使用当前有效解读与可复用模板</p></div>
        <button class="icon-button" aria-label="关闭 PPT 导出" :disabled="busy" @click="close"><X :size="20" /></button></header>
      <div class="drawer-body">
        <fieldset :disabled="busy"><legend>选择内容范围</legend>
          <label class="export-choice"><input v-model="scope" type="radio" value="confirmed" />仅工程师已确认项</label>
          <label class="export-choice"><input v-model="scope" type="radio" value="draft" />送审草稿，包含待审核和有疑问事项</label>
        </fieldset>
        <label class="export-choice"><input v-model="includeEvidence" type="checkbox" :disabled="busy" />附新旧 PDF 原页图示与出处</label>
        <label class="export-choice"><input v-model="includeEditorial" type="checkbox" :disabled="busy" />包含表达与结构调整</label>
        <details class="source-details"><summary>选择具体事项 · {{ included.length }} / {{ eligible.length }} 项</summary>
          <button class="text-button" :disabled="busy" @click="chooseAll">全选当前范围</button>
          <button class="text-button" :disabled="busy" @click="selected = []">清空选择</button>
          <div class="export-items"><label v-for="row in eligible" :key="row.id" class="export-choice"><input v-model="selected" type="checkbox" :value="row.id" :disabled="busy" />
            <span>{{ row.title }}<small>{{ names[row.topic] }} · {{ statuses[row.status] }}</small></span></label></div>
        </details>
        <section class="export-summary"><h3>本次输出</h3><p>{{ included.length }} 项解读，{{ questionCount }} 条未关闭疑问。</p>
          <p>整体变化、重点变化、工程主题、具体解读、新旧要求及待核对事项按页组织。长内容自动分页，文字和参数表可编辑。</p>
          <p>人工修正与已采纳的 AI 建议会进入本次导出。工程师确认后仍保留的技术未决项会一并列出，供专家审阅。</p></section>
        <p v-if="!eligible.length" class="empty">当前范围没有可导出事项。可以先确认解读，或切换为送审草稿。</p>
        <p v-if="error" class="action-error" role="alert">{{ error }}</p>
        <p v-if="busy" role="status"><LoaderCircle class="spin" :size="17" />正在生成 PPT，含原页的长稿可能需要一些时间…</p>
        <a class="text-button" href="/api/interpretation/presentation-template" download><FileSliders :size="16" />下载可复用空白模板</a>
      </div>
      <footer class="drawer-footer"><small>导出为送审材料，专家审核沿用部门流程</small>
        <button class="button primary" :disabled="busy || !included.length" @click="download"><LoaderCircle v-if="busy" class="spin" :size="16" /><Download v-else :size="16" />{{ busy ? '正在生成…' : '生成并下载 PPT' }}</button></footer>
    </div>
  </dialog>
</template>
