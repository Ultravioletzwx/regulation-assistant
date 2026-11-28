<script setup>
import { computed, onUnmounted, ref } from 'vue'
import { ArrowUpRight, CircleAlert, LoaderCircle, RefreshCw, Sparkles } from 'lucide-vue-next'
import { request } from './useInterpretation'

const props = defineProps({ taskId: String, runId: String, item: Object, question: Object,
  jobs: Array, sources: Object, disabled: Boolean, configured: Boolean })
const emit = defineEmits(['changed', 'busy', 'source'])
const busy = ref(false), error = ref(''), retry = ref(null)
const jobs = computed(() => (props.jobs || []).filter(job => job.conclusion_id === props.item.id))
const latest = computed(() => jobs.value.at(-1))
const working = computed(() => latest.value?.status === 'running')
const stale = computed(() => latest.value && (latest.value.base_revision !== props.item.revision ||
  latest.value.question.revision !== props.question?.revision || props.question?.status !== 'open'))
const labels = { running: 'AI 正在复核', ready: '建议待处理', failed: '复核未完成', adopted: '已采纳，等待审核', retained: '已保留原解读' }
const latestLabel = computed(() => latest.value?.status === 'adopted' && props.item.status === 'approved' ? '已采纳，并已确认' : labels[latest.value?.status])
const types = { substantive: '技术变化', editorial: '表达与结构调整', uncertain: '待核对' }
const canStart = computed(() => props.question?.status === 'open' &&
  (props.question.reason !== 'legacy' || props.question.note?.trim()) && props.configured)
const api = computed(() => `/api/tasks/${props.taskId}/interpretation/conclusions/${props.item.id}/reanalyses`)
function date(value) { return value ? new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '' }
function sourceFor(piece) { return latest.value?.added_sources?.[piece.source_id] || props.sources?.[piece.source_id] }
async function execute(job) {
  if (busy.value || props.disabled) return
  busy.value = true; error.value = ''; retry.value = job; emit('busy', true)
  try {
    await request(job.url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(job.body) })
    retry.value = null; emit('changed', job.action)
  } catch (failure) {
    error.value = failure.message || '请求尚未确认，可以重试；原解读继续保留。'
    if (failure.status && failure.status < 500) retry.value = null
  } finally { busy.value = false; emit('busy', false) }
}
function start() {
  if (!canStart.value || working.value) return
  execute({ action: 'start', url: api.value, body: { run_id: props.runId, revision: props.item.revision,
    question_id: props.question.id, question_revision: props.question.revision, request_id: crypto.randomUUID() } })
}
function decide(action) {
  execute({ action, url: `${api.value}/${latest.value.id}/decision`, body: {
    run_id: props.runId, revision: props.item.revision, request_id: crypto.randomUUID(), action } })
}
onUnmounted(() => emit('busy', false))
</script>

<template>
  <section v-if="question || jobs.length" id="ai-reanalysis" class="reanalysis-section" aria-label="AI 疑问复核">
    <div class="reanalysis-heading"><div><h2><Sparkles :size="18" />AI 疑问复核</h2>
      <p>重新核对关联条款、附件与原页，由你决定是否采用建议。</p></div>
      <button class="button secondary" :disabled="!canStart || working || busy || disabled" @click="start">
        <LoaderCircle v-if="working || busy" class="spin" :size="16" /><RefreshCw v-else :size="16" />
        {{ working ? '正在复核…' : latest ? '重新复核' : '让 AI 复核' }}
      </button></div>
    <p v-if="question?.reason === 'legacy' && !question.note" class="muted">请先补充疑问的原因或说明，AI 才能针对问题核查。</p>
    <p v-if="error" class="action-error" role="alert"><CircleAlert :size="16" />{{ error }}
      <button v-if="retry" class="text-button" :disabled="busy || disabled" @click="execute(retry)">重试请求</button></p>
    <template v-if="latest">
      <div class="reanalysis-status" role="status"><strong>{{ latestLabel }}</strong><small>{{ date(latest.completed_at || latest.created_at) }}</small></div>
      <p v-if="working"><LoaderCircle class="spin" :size="16" /> {{ latest.progress }}</p>
      <p v-if="latest.status === 'failed'" class="action-error">{{ latest.error || latest.progress }}</p>
      <template v-if="latest.proposal">
        <p class="reanalysis-answer">{{ latest.proposal.answer }}</p>
        <div v-if="latest.status === 'ready'" class="proposal-comparison">
          <div><h3>当前解读</h3><p>{{ item.reviewed_summary ?? item.summary }}</p></div>
          <div><h3>AI 建议解读 · {{ types[latest.proposal.classification] }}</h3><p>{{ latest.proposal.summary }}</p></div>
        </div>
        <details class="source-details"><summary>查看复核变化、工程关注与原文依据</summary>
          <p v-if="latest.proposal.engineering_impact">{{ latest.proposal.engineering_impact }}</p>
          <section v-for="(finding, index) in latest.proposal.findings" :key="index" class="requirements-block">
            <h3>{{ finding.title }}</h3><p>{{ finding.explanation }}</p>
            <div class="side-by-side"><div><small>旧版</small><p>{{ finding.old_requirement }}</p></div>
              <div><small>新版</small><p>{{ finding.new_requirement }}</p></div></div>
            <blockquote v-for="(piece, n) in finding.evidence" :key="n"><p>{{ piece.quote }}</p>
              <button v-if="sourceFor(piece)" class="text-button" @click="emit('source', sourceFor(piece))">
                {{ sourceFor(piece).filename }} · 第 {{ sourceFor(piece).page }} 页
                {{ sourceFor(piece).method === 'vision' ? ' · 视觉识别，需核对' : '' }}<ArrowUpRight :size="13" /></button></blockquote>
          </section>
          <section v-if="latest.proposal.resolved_issues?.length"><h3>AI 提议解除的未决问题</h3>
            <div v-for="issue in latest.proposal.resolved_issues" :key="issue.issue"><p>{{ issue.issue }}：{{ issue.explanation }}</p>
              <blockquote v-for="(piece, n) in issue.evidence" :key="n"><p>{{ piece.quote }}</p>
                <button v-if="sourceFor(piece)" class="text-button" @click="emit('source', sourceFor(piece))">
                  {{ sourceFor(piece).filename }} · 第 {{ sourceFor(piece).page }} 页<ArrowUpRight :size="13" /></button></blockquote>
            </div></section>
          <section v-if="latest.proposal.updated_issues?.length"><h3>核对事项的修订</h3>
            <div v-for="issue in latest.proposal.updated_issues" :key="issue.original_issue"><p><small>原问题</small> {{ issue.original_issue }}</p>
              <p><strong>仍需核对：</strong>{{ issue.updated_issue }}</p><p>{{ issue.explanation }}</p>
              <blockquote v-for="(piece, n) in issue.evidence" :key="n"><p>{{ piece.quote }}</p>
                <button v-if="sourceFor(piece)" class="text-button" @click="emit('source', sourceFor(piece))">
                  {{ sourceFor(piece).filename }} · 第 {{ sourceFor(piece).page }} 页<ArrowUpRight :size="13" /></button></blockquote>
            </div></section>
          <section v-if="latest.proposal.unresolved.length"><h3>仍需核对</h3><ul><li v-for="issue in latest.proposal.unresolved" :key="issue">{{ issue }}</li></ul></section>
          <small>本次复核读取 {{ latest.pages?.length || 0 }} 页原件。建议与原 AI 初稿、人工修改记录分别保存。</small>
        </details>
        <div v-if="latest.status === 'ready'" class="proposal-decision">
          <p v-if="stale" class="amber">复核后结论或疑问已发生修改，此建议只能参考，请重新复核后再采纳。</p>
          <p v-else>采纳后更新本条解读，疑问继续保留。完成核对后再点击“确认并关闭疑问”。</p>
          <div><button class="button quiet" :disabled="busy || disabled" @click="decide('retain')">保留当前解读</button>
            <button class="button primary" :disabled="busy || disabled || stale" @click="decide('adopt')">采纳建议，继续审核</button></div>
        </div>
      </template>
      <details v-if="jobs.length > 1" class="source-details"><summary>历史复核（{{ jobs.length - 1 }} 次）</summary>
        <section v-for="job in jobs.slice(0, -1).slice().reverse()" :key="job.id"><h3>{{ labels[job.status] }} · {{ date(job.created_at) }}</h3>
          <p>{{ job.proposal?.answer || job.error || job.progress }}</p><p v-if="job.proposal">{{ job.proposal.summary }}</p></section></details>
    </template>
  </section>
</template>
