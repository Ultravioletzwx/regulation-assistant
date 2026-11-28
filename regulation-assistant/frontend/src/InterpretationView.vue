<script setup>
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import {
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  BookOpen,
  Check,
  ChevronRight,
  CircleAlert,
  FileText,
  Download,
  Grid2X2,
  Layers3,
  LoaderCircle,
  Maximize2,
  Menu,
  MessageCircleQuestion,
  RefreshCw,
  X,
} from 'lucide-vue-next'
import EvidencePreview from './EvidencePreview.vue'
import ReviewPanel from './ReviewPanel.vue'
import SourcePanel from './SourcePanel.vue'
import ReanalysisPanel from './ReanalysisPanel.vue'
import PresentationExport from './PresentationExport.vue'
import { request, useInterpretation } from './useInterpretation'

const props = defineProps({ task: Object, clauses: Array, autoStart: Boolean })
const emit = defineEmits(['home', 'updated', 'dirty'])
const {
  result,
  configured,
  loadingError,
  busy,
  saveError,
  errorStatus,
  errorTarget,
  retryJob,
  conclusions,
  openQuestions,
  total,
  approved,
  load,
  start,
  record,
  refreshOverview,
  submit,
  retry,
  reloadConflict,
} = useInterpretation(props.task.id, props.autoStart, (value) =>
  emit('updated', value)
)
const names = {
  barrier: '壁障与碰撞条件',
  occupants: '假人及乘员布置',
  measurement: '测量与数据采集',
  rating: '评价方法与限值',
  procedure: '试前准备与试后检查',
  references: '技术附件与引用',
}
const types = {
  substantive: '技术变化',
  uncertain: 'AI 待核对',
  editorial: '表达与结构调整',
}
const reasons = {
  interpretation: '解读结论存疑',
  numeric: '数值或单位有误',
  pairing: '新旧条款对应不正确',
  evidence: '证据不足',
  other: '其他问题',
  legacy: '历史标记，尚未填写问题',
}
const actions = {
  approved: '确认了解读',
  edited: '修改了解读',
  edited_and_approved: '修改并确认了解读',
  reopened: '撤销确认 / 回到未审核',
  question_created: '提出疑问',
  question_updated: '补充疑问',
  question_closed: '关闭疑问',
  question_marked: '标记存疑',
  legacy_approved: '历史确认',
  legacy_needs_edit: '历史存疑',
  legacy_pending: '历史未审核',
  reanalysis_adopted: '采纳了 AI 复核建议，等待审核',
}
const topic = ref(''),
  selectedId = ref(''),
  category = ref('substantive'),
  relatedIds = ref([])
const editing = ref(false),
  draft = ref(''),
  reviewNote = ref(''),
  questionDirty = ref(false)
const sourceId = ref(''),
  sourcePage = ref(1),
  pdfOpen = ref(false),
  materialsOpen = ref(false),
  mobileNav = ref(false)
const recheckBusy = ref(false), previewSources = ref({})
const presentationExport = ref(null)
const reviewPanel = ref(null),
  questionList = ref(null),
  zoomDialog = ref(null),
  showClosed = ref(false)
const notice = ref(''),
  diffs = ref({}),
  diffError = ref(''),
  historyExpanded = ref(false)
let toastTimer,
  restored = false
const selected = computed(() =>
  conclusions.value.find((c) => c.id === selectedId.value)
)
const selectedQuestion = computed(() =>
  openQuestions.value.find((q) => q.conclusion_id === selectedId.value)
)
const dirty = computed(
  () =>
    questionDirty.value ||
    (editing.value &&
      selected.value &&
      (draft.value !==
        (selected.value.reviewed_summary ?? selected.value.summary) ||
        reviewNote.value !== (selected.value.review_note || '')))
)
const topics = computed(() =>
  Object.entries(names).map(([key, name]) => ({
    key,
    name,
    summary:
      (result.value.topics || []).find((t) => t.topic === key)?.summary || '',
    count: conclusions.value.filter(
      (c) => c.topic === key && c.classification !== 'editorial'
    ).length,
  }))
)
const byTopic = computed(() =>
  conclusions.value.filter((c) => c.topic === topic.value)
)
const counts = computed(() =>
  Object.fromEntries(
    Object.keys(types).map((key) => [
      key,
      byTopic.value.filter((c) => c.classification === key).length,
    ])
  )
)
const visible = computed(() =>
  byTopic.value.filter(
    (c) =>
      c.classification === category.value &&
      (!relatedIds.value.length || relatedIds.value.includes(c.id))
  )
)
const requirements = computed(() =>
  selected.value?.reviewed_findings || (result.value.findings || []).filter((f) =>
    selected.value?.member_ids.includes(f.id)
  )
)
const originalClauses = computed(() => {
  const ids = new Set(requirements.value.flatMap((f) => f.unit_ids))
  return props.clauses.filter((c) => ids.has(c.id))
})
const normalize = (v) => String(v ?? '').replace(/\s+/g, '')
function fieldsFor(item) {
  if (item?.reviewed_findings) return []
  const ids = new Set(
    (result.value.findings || [])
      .filter((f) => item?.member_ids.includes(f.id))
      .flatMap((f) => f.unit_ids)
  )
  return props.clauses
    .filter((c) => ids.has(c.id))
    .flatMap((c) =>
      (c.fields || []).filter(
        (f) =>
          f.old &&
          f.new &&
          normalize(c.old?.text).includes(normalize(f.old)) &&
          normalize(c.new?.text).includes(normalize(f.new))
      )
    )
}
const parameters = computed(() => fieldsFor(selected.value))
const highlightViews = computed(() =>
  (result.value.highlights || []).map((point) => {
    const matches = conclusions.value.filter((c) =>
      c.member_ids.some((id) => point.member_ids.includes(id))
    )
    const field =
      matches.length === 1
        ? fieldsFor(matches[0]).find(
            (f) =>
              normalize(point.text).includes(normalize(f.old)) &&
              normalize(point.text).includes(normalize(f.new))
          )
        : null
    return {
      ...point,
      title:
        matches.length === 1
          ? matches[0].title
          : matches.length
            ? names[matches[0].topic] + '的相关要求调整'
            : '重点修订',
      field,
    }
  })
)

const evidence = computed(() => selected.value?.evidence || [])
const source = computed(() => result.value.sources?.[sourceId.value] || previewSources.value[sourceId.value])
const sourceDocument = computed(() =>
  props.task.documents.find((d) => d.id === source.value?.document)
)
const sourceItem = computed(() =>
  Object.fromEntries(
    ['old', 'new'].map((side) => [
      side,
      source.value?.side === side
        ? source.value
        : result.value.sources?.[
            evidence.value.find(
              (e) => result.value.sources[e.source_id]?.side === side
            )?.source_id
          ] || null,
    ])
  )
)
const sourceRange = computed(() =>
  source.value
    ? `第 ${source.value.page}${source.value.end_page !== source.value.page ? '–' + source.value.end_page : ''} 页`
    : ''
)
const sourceChoices = computed(() => [
  ...new Set(evidence.value.map((e) => e.source_id)),
])
const history = computed(() =>
  (result.value.review_history || [])
    .filter((h) => h.conclusion_id === selectedId.value)
    .slice()
    .reverse()
)
const shownHistory = computed(() =>
  historyExpanded.value ? history.value : history.value.slice(0, 5)
)
const displayedQuestions = computed(() =>
  (result.value.questions || [])
    .filter((q) => showClosed.value || q.status === 'open')
    .slice()
    .reverse()
)
const metering = computed(() =>
  [...(result.value.usage || []), ...(result.value.evidence_inspection_usage || [])].reduce(
    (m, c) => ({
      input: m.input + (c.usage?.prompt_tokens || 0),
      output: m.output + (c.usage?.completion_tokens || 0),
    }),
    { input: 0, output: 0 }
  )
)
function date(value) {
  return value
    ? new Date(value).toLocaleString('zh-CN', {
        timeZone: 'Asia/Shanghai',
        hour12: false,
      })
    : '时间未记录'
}
function state(c) {
  return { pending: '未审核', approved: '已确认', needs_edit: '有疑问' }[
    c.status
  ]
}
function notify(text) {
  notice.value = text
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => {
    notice.value = ''
  }, 4800)
}
function canNavigate() {
  if (busy.value) {
    notify('正在保存，请稍候。')
    return false
  }
  if (retryJob.value) {
    notify('上次保存尚未确认，请先重试保存。')
    return false
  }
  if (dirty.value) {
    notify('存在未保存的修改，请先保存或取消修改。')
    return false
  }
  return true
}
function updateUrl() {
  const url = new URL(location.href)
  for (const key of ['topic', 'item', 'pdf']) url.searchParams.delete(key)
  if (topic.value) url.searchParams.set('topic', topic.value)
  if (selectedId.value) url.searchParams.set('item', selectedId.value)
  if (pdfOpen.value) url.searchParams.set('pdf', '1')
  window.history.replaceState({}, '', url)
}
function openTopic(key = '') {
  if (!canNavigate()) return
  const same = topic.value === key
  topic.value = key
  selectedId.value = ''
  editing.value = false
  relatedIds.value = []
  mobileNav.value = false
  if (!same || !counts.value[category.value])
    category.value = counts.value.substantive
      ? 'substantive'
      : counts.value.uncertain
        ? 'uncertain'
        : 'editorial'
  updateUrl()
  record(key ? 'topic_open' : 'overview_open', key)
  window.scrollTo(0, 0)
}
function selectSource(id, measure = true) {
  if (!result.value.sources?.[id]) return
  sourceId.value = id
  sourcePage.value = result.value.sources[id].page
  if (measure) record('evidence_open', id)
}
function inspect(item) {
  if (!item || !canNavigate()) return false
  const preferred = source.value?.side || 'new'
  topic.value = item.topic
  selectedId.value = item.id
  category.value = item.classification
  editing.value = false
  relatedIds.value = []
  mobileNav.value = false
  historyExpanded.value = false
  diffs.value = {}
  diffError.value = ''
  const first =
    item.evidence.find(
      (e) => result.value.sources?.[e.source_id]?.side === preferred
    ) || item.evidence[0]
  if (first) selectSource(first.source_id, false)
  else sourceId.value = ''
  updateUrl()
  record('detail_open', item.id)
  window.scrollTo(0, 0)
  return true
}
function inspectHighlight(point) {
  const matches = conclusions.value.filter((c) =>
    c.member_ids.some((id) => point.member_ids.includes(id))
  )
  if (matches.length === 1) inspect(matches[0])
  else if (matches.length && canNavigate()) {
    openTopic(matches[0].topic)
    relatedIds.value = matches.map((c) => c.id)
    category.value = matches[0].classification
  }
}
function beginEdit() {
  draft.value = selected.value.reviewed_summary ?? selected.value.summary
  reviewNote.value = selected.value.review_note || ''
  editing.value = true
  record('edit_open', selectedId.value)
}
async function saveReview(status) {
  if (editing.value && !draft.value.trim()) {
    notify('请保留解读结论后再保存。')
    return
  }
  const payload = {
    status,
    resolve_question: status === 'approved' && !!selectedQuestion.value,
  }
  if (editing.value)
    Object.assign(payload, {
      summary: draft.value,
      review_note: reviewNote.value,
    })
  if (await submit(selectedId.value, payload)) {
    editing.value = false
    notify(
      status === 'approved'
        ? '本条解读已确认并保存，进度已更新。'
        : '修改已保存，仍需继续审核。'
    )
  }
}
async function submitQuestion(payload) {
  if (await submit(selectedId.value, payload, 'question')) {
    reviewPanel.value?.finishQuestion()
    notify('疑问已记录，并已加入“我的疑问”。')
  }
}
async function retryAction() {
  const job = retryJob.value
  if (await retry()) {
    if (job.kind === 'question' && job.body.action === 'upsert')
      reviewPanel.value?.finishQuestion()
    else if (job.kind === 'review') editing.value = false
    notify('保存已确认，审核状态与进度已更新。')
  }
}
async function reloadLatest() {
  if (await reloadConflict()) {
    await nextTick()
    reviewPanel.value?.rebaseQuestion()
    notify('已读取最新结果，本地草稿仍保留。请核对后再保存。')
  }
}
async function undo() {
  if (await submit(selectedId.value, { status: 'pending' }))
    notify('已撤销确认，历史记录继续保留。')
}
async function showQuestions() {
  if (!canNavigate()) return
  await nextTick()
  questionList.value.showModal()
}
function closeQuestions() {
  if (canNavigate()) questionList.value.close()
}
async function amendQuestion(q) {
  const item = conclusions.value.find((c) => c.id === q.conclusion_id)
  if (!canNavigate()) return
  questionList.value.close()
  if (inspect(item)) {
    await nextTick()
    reviewPanel.value?.openQuestion()
  }
}
function inspectQuestion(q) {
  if (!canNavigate()) return
  questionList.value.close()
  inspect(conclusions.value.find((c) => c.id === q.conclusion_id))
}
async function closeQuestion(q) {
  if (
    await submit(
      q.conclusion_id,
      { action: 'close', question_id: q.id, question_revision: q.revision },
      'question'
    )
  )
    notify('疑问已关闭，本条回到未审核状态。')
}
function showMaterials() {
  if (canNavigate()) materialsOpen.value = true
}
function inspectFromSource(id) {
  if (!canNavigate()) return
  materialsOpen.value = false
  inspect(conclusions.value.find((c) => c.id === id))
}
function togglePdf() {
  pdfOpen.value = !pdfOpen.value
  updateUrl()
  if (pdfOpen.value && sourceId.value) record('evidence_open', sourceId.value)
}
function openCitation(id) {
  selectSource(id)
  pdfOpen.value = true
  updateUrl()
}
function switchSide(side) {
  const piece = evidence.value.find(
    (e) => result.value.sources[e.source_id]?.side === side
  )
  if (piece) selectSource(piece.source_id)
}
async function loadDiff(event) {
  if (!event.target.open) return
  try {
    const entries = await Promise.all(
      originalClauses.value
        .filter((c) => c.old && c.new)
        .map(async (c) => [
          c.id,
          await request(
            '/api/tasks/' +
              props.task.id +
              '/changes/' +
              c.id +
              '/text-diff?revision=' +
              c.revision
          ),
        ])
    )
    diffs.value = Object.fromEntries(entries)
  } catch (e) {
    diffError.value = e.message
  }
}
function beforeUnload(e) {
  e.preventDefault()
  e.returnValue = true
}
async function reanalysisChanged(action) {
  await load()
  if (action === 'adopt') refreshOverview()
}
async function inspectReanalysis(question) {
  inspectQuestion(question)
  await nextTick()
  document.getElementById('ai-reanalysis')?.scrollIntoView({ block: 'start', behavior: 'smooth' })
}
function openRecheckSource(value) {
  previewSources.value[value.id] = value
  sourceId.value = value.id
  sourcePage.value = value.page
  pdfOpen.value = true
}
function showPresentationExport() {
  if (canNavigate()) presentationExport.value.open()
}
watch(dirty, (value) => {
  emit('dirty', Boolean(value))
  if (value) window.addEventListener('beforeunload', beforeUnload)
  else window.removeEventListener('beforeunload', beforeUnload)
})
watch(
  () => result.value.status,
  async (status) => {
    if (status !== 'ready' || restored) return
    restored = true
    const query = new URLSearchParams(location.search),
      item = conclusions.value.find((c) => c.id === query.get('item'))
    if (item) inspect(item)
    else if (names[query.get('topic')]) openTopic(query.get('topic'))
    pdfOpen.value = query.get('pdf') === '1'
  }
)
onUnmounted(() => {
  clearTimeout(toastTimer)
  window.removeEventListener('beforeunload', beforeUnload)
})
</script>

<template>
  <div class="shell workbench">
    <aside :class="['sidebar', { 'mobile-open': mobileNav }]">
      <button class="brand" @click="canNavigate() && emit('home')">
        <span class="brand-mark"><Layers3 :size="20" /></span>法规研析
      </button>
      <div class="workspace">
        <strong>{{ task.condition }} · 法规研读</strong
        ><span
          >{{ task.old_version || '新版摘录' }} → {{ task.new_version }}</span
        >
      </div>
      <button
        :class="['nav', { active: !topic && !selected }]"
        @click="openTopic()"
      >
        <span><Grid2X2 :size="17" />整体概览</span>
      </button>
      <div class="side-label">工程主题</div>
      <button
        v-for="item in topics"
        :key="item.key"
        :class="['nav', { active: topic === item.key }]"
        @click="openTopic(item.key)"
      >
        <span>{{ item.name }}</span><small>{{ item.count }}</small>
      </button>
      <div class="side-label">审核工作</div>
      <button
        class="nav"
        :disabled="result.status !== 'ready'"
        @click="showQuestions"
      >
        <span><MessageCircleQuestion :size="17" />我的疑问</span
        ><small>{{ openQuestions.length }}</small></button
      ><button class="nav" @click="showMaterials">
        <span><FileText :size="17" />资料与溯源</span>
      </button>
      <div class="side-foot">
        <button class="text-button" @click="canNavigate() && emit('home')">
          <ArrowLeft :size="14" />返回项目列表</button
        ><small>车内乘员被动安全</small>
      </div>
    </aside>
    <div class="workspace-main">
      <header class="topbar">
        <div class="topbar-title">
          <button
            class="icon-button mobile-menu"
            aria-label="切换主题目录"
            @click="mobileNav = !mobileNav"
          >
            <Menu :size="20" /></button
          ><strong>{{ task.title }}</strong>
        </div>
        <div class="top-actions">
          <span v-if="result.status === 'ready'"
            ><span class="good">已确认 {{ approved }}</span> /
            {{ total }} 项</span
          ><button :disabled="result.status !== 'ready'" @click="showQuestions">
            <MessageCircleQuestion :size="16" />我的疑问
            {{ openQuestions.length }}</button
          ><button @click="showMaterials">
            <FileText :size="16" />资料与溯源
          </button>
          <button :disabled="result.status !== 'ready' || recheckBusy" @click="showPresentationExport"><Download :size="16" />送审 PPT</button>
        </div>
      </header>
      <main class="content">
        <div v-if="loadingError" class="action-error" role="alert">
          <CircleAlert :size="18" />
          <div>
            {{ loadingError
            }}<button class="text-button" @click="load">重新加载</button>
          </div>
        </div>
        <section v-if="result.status !== 'ready'" class="analysis-state">
          <h1>AI 法规解读</h1>
          <p v-if="result.status === 'loading'">
            <LoaderCircle class="spin" :size="18" />正在读取解读状态…
          </p>
          <p v-else-if="result.status === 'running'" role="status">
            <LoaderCircle class="spin" :size="18" />{{ result.progress }}
          </p>
          <template v-else
            ><p>
              {{
                result.status === 'failed'
                  ? result.progress
                  : '梳理整体变化、工程主题和具体要求，并关联新旧原文依据。'
              }}
            </p>
            <button
              class="button primary"
              :disabled="busy || !configured"
              @click="start"
            >
              <RefreshCw :size="16" />{{
                result.status === 'failed' ? '继续 AI 解读' : '开始 AI 解读'
              }}
            </button>
            <p v-if="!configured" class="muted">
              模型接口尚未配置，已有资料仍可在“资料与溯源”中查看。
            </p></template
          >
        </section>
        <template v-else>
          <p
            v-if="result.summary_refresh_status === 'running'"
            class="overview-note"
            role="status"
          >
            <LoaderCircle
              :size="15"
              class="spin"
            />正在根据已保存的解读更新概览。
          </p>
          <p
            v-else-if="result.summary_needs_refresh"
            class="overview-note amber"
          >
            {{ result.summary_refresh_error || '解读已修正，概览需要更新。' }}
            <button class="text-button" @click="refreshOverview">
              更新概览
            </button>
          </p>
          <template v-if="!selected && !topic">
            <div class="page-title">
              <div>
                <h1>读懂这次法规修订</h1>
                <div class="meta">
                  <span>{{ task.condition }}</span><span
                    >{{ task.old_version || '新版摘录' }} →
                    {{ task.new_version }}</span
                  ><span>{{ result.coverage?.units }} 个条款单元</span>
                </div>
              </div>
              <button
                class="button quiet"
                @click="
                  openTopic(topics.find((t) => t.count)?.key || 'barrier')
                "
              >
                开始研读 <ArrowRight :size="16" />
              </button>
            </div>
            <section class="intro">
              <h2>总体变化</h2>
              <p>{{ result.summary }}</p>
            </section>
            <div class="overview-grid">
              <section>
                <div class="section-title">
                  <h2>重点变化</h2>
                  <small>点击查看相关工程事项</small>
                </div>
                <button
                  v-for="(point, i) in highlightViews"
                  :key="i"
                  class="highlight"
                  @click="inspectHighlight(point)"
                >
                  <div>
                    <h3>{{ point.title }}</h3>
                    <div v-if="point.field" class="values">
                      <strong class="old">{{
                        point.field.old
                      }}</strong><ArrowRight :size="18" /><strong
                        >{{ point.field.new }}
                        <small>{{ point.field.unit }}</small></strong
                      ><small>原文参数对照</small>
                    </div>
                    <p v-else>{{ point.text }}</p>
                  </div>
                  <ArrowRight :size="17" />
                </button>
                <p v-if="!result.highlights?.length" class="empty">
                  本范围暂无需要单列的重点变化，可按工程主题继续查看。
                </p>
              </section>
              <aside class="topic-list">
                <h2>从工程主题进入</h2>
                <button
                  v-for="item in topics"
                  :key="item.key"
                  class="topic-row"
                  @click="openTopic(item.key)"
                >
                  <span>{{ item.name }}</span><small
                    >{{ item.count }} 项 <ChevronRight :size="14"
                  /></small>
                </button>
                <p class="topic-note">
                  先看主题总结，再逐项查看变化。AI
                  待核对事项与工程师提出的疑问分别管理。
                </p>
              </aside>
            </div>
          </template>
          <template v-else-if="!selected">
            <div class="bread">
              <button @click="openTopic()">整体概览</button
              ><ChevronRight :size="14" /><span>{{ names[topic] }}</span>
            </div>
            <div class="page-title">
              <div>
                <h1>{{ names[topic] }}</h1>
                <div class="meta">
                  <span
                    >{{
                      topics.find((t) => t.key === topic)?.count
                    }}
                    项变化与待核对事项</span
                  >
                </div>
              </div>
            </div>
            <p class="theme-summary">
              {{ topics.find((t) => t.key === topic)?.summary }}
            </p>
            <p v-if="relatedIds.length" class="overview-note">
              当前显示与该重点相关的事项。<button
                class="text-button"
                @click="relatedIds = []"
              >
                查看本主题全部
              </button>
            </p>
            <nav class="filters" aria-label="事项分类">
              <button
                v-for="(label, key) in types"
                :key="key"
                :class="{ active: category === key }"
                @click="category = key"
              >
                {{ label }} <small>{{ counts[key] }}</small>
              </button>
            </nav>
            <button
              v-for="item in visible"
              :key="item.id"
              class="change-row"
              @click="inspect(item)"
            >
              <div>
                <h3>{{ item.title }}</h3>
                <p>{{ item.reviewed_summary ?? item.summary }}</p>
              </div>
              <span
                :class="[
                  'row-tail',
                  {
                    good: item.status === 'approved',
                    amber: item.status === 'needs_edit',
                  },
                ]"
                ><Check v-if="item.status === 'approved'" :size="15" />{{
                  state(item)
                }}<ChevronRight :size="16"
              /></span>
            </button>
            <p v-if="!visible.length" class="empty">
              此类别暂无事项，可切换其他类别查看。
            </p>
          </template>
          <template v-else>
            <button class="back" @click="openTopic(topic)">
              <ArrowLeft :size="14" />返回{{ names[topic] }}
            </button>
            <div
              :class="['detail-layout', { 'with-evidence': pdfOpen && source }]"
            >
              <article class="article">
                <div class="article-top">
                  <span
                    :class="[
                      'tag',
                      { amber: selected.classification === 'uncertain' },
                    ]"
                    >{{ types[selected.classification] }}</span><button
                    class="text-button"
                    :aria-pressed="pdfOpen"
                    @click="togglePdf"
                  >
                    <BookOpen :size="16" />{{
                      pdfOpen ? '收起原文' : '查看原文 PDF'
                    }}
                  </button>
                </div>
                <h1>{{ selected.title }}</h1>
                <template v-if="editing"
                  ><label for="review-summary">解读结论</label
                  ><textarea
                    id="review-summary"
                    v-model="draft"
                    rows="7"
                    maxlength="2400"
                    :disabled="busy || !!retryJob"
                  /><label for="review-note" class="edit-note-label"
                    >补充意见 <small>（选填）</small></label
                  ><textarea
                    id="review-note"
                    v-model="reviewNote"
                    rows="2"
                    maxlength="1800"
                    :disabled="busy || !!retryJob"
                  />
                  <details class="source-details">
                    <summary>查看当前已保存的解读</summary>
                    <p>{{ selected.reviewed_summary ?? selected.summary }}</p>
                  </details></template
                >
                <p v-else class="reading">
                  {{ selected.reviewed_summary ?? selected.summary }}
                </p>
                <section
                  v-if="parameters.length && !editing"
                  class="parameter-section"
                >
                  <h2>原文参数对照</h2>
                  <div
                    v-for="(field, i) in parameters"
                    :key="i"
                    class="parameter-row"
                  >
                    <h3>{{ field.name }}</h3>
                    <div class="comparison">
                      <div>
                        <small>旧版</small
                        ><strong class="old"
                          >{{ field.old }}
                          <small>{{ field.unit }}</small></strong
                        >
                        <p>{{ field.old_tolerance || '—' }}</p>
                      </div>
                      <ArrowRight :size="22" />
                      <div>
                        <small>新版</small
                        ><strong class="new"
                          >{{ field.new }}
                          <small>{{ field.unit }}</small></strong
                        >
                        <p>{{ field.new_tolerance || '—' }}</p>
                      </div>
                    </div>
                  </div>
                </section>
                <section
                  v-if="selected.engineering_impact && !editing"
                  class="article-section"
                >
                  <h2>工程关注</h2>
                  <p>{{ selected.engineering_impact }}</p>
                </section>
                <section
                  v-if="selected.unresolved?.length"
                  class="article-section unresolved"
                >
                  <h2>还需要核对</h2>
                  <ul>
                    <li v-for="issue in selected.unresolved" :key="issue">
                      {{ issue }}
                    </li>
                  </ul>
                  <small>确认本条解读不会自动消除这些证据或技术未决项。</small>
                </section>
                <section v-if="selectedQuestion" class="inline-question">
                  <strong>这项解读有一条未处理疑问</strong>
                  <p>{{ reasons[selectedQuestion.reason] }}</p>
                  <p v-if="selectedQuestion.note">
                    {{ selectedQuestion.note }}
                  </p>
                  <button
                    class="text-button"
                    :disabled="busy || !!retryJob || editing"
                    @click="reviewPanel.openQuestion()"
                  >
                    补充或修改疑问 <ArrowRight :size="14" />
                  </button>
                </section>
                <ReanalysisPanel :key="selected.id" :task-id="task.id" :run-id="result.run_id"
                  :item="selected" :question="selectedQuestion" :jobs="result.reanalyses || []"
                  :sources="result.sources" :disabled="busy || !!retryJob || editing" :configured="configured"
                  @changed="reanalysisChanged" @busy="recheckBusy = $event" @source="openRecheckSource" />
                <details class="source-details">
                  <summary><FileText :size="16" />新旧要求与具体变化点</summary>
                  <div
                    v-for="(finding, index) in requirements"
                    :key="finding.id || index"
                    class="requirements-block"
                  >
                    <h3>{{ finding.title }}</h3>
                    <p v-if="finding.explanation" class="finding-explanation">
                      {{ finding.explanation }}
                    </p>
                    <div class="side-by-side">
                      <div>
                        <strong>旧版要求</strong>
                        <p>{{ finding.old_requirement || '缺少对应证据' }}</p>
                      </div>
                      <div>
                        <strong>新版要求</strong>
                        <p>{{ finding.new_requirement || '缺少对应证据' }}</p>
                      </div>
                    </div>
                  </div>
                  <button
                    v-for="(piece, i) in evidence"
                    :key="i"
                    class="citation-button"
                    @click="openCitation(piece.source_id)"
                  >
                    <span
                      >{{
                        result.sources[piece.source_id].side === 'old'
                          ? '旧版'
                          : '新版'
                      }}
                      · {{ result.sources[piece.source_id].number }} · PDF 第
                      {{ result.sources[piece.source_id].page }} 页</span
                    ><q>{{ piece.quote }}</q>
                  </button>
                </details>
                <details class="source-details" @toggle="loadDiff">
                  <summary><Layers3 :size="16" />原文高亮对照</summary>
                  <p v-if="diffError" class="form-error">{{ diffError }}</p>
                  <div
                    v-for="clause in originalClauses"
                    :key="clause.id"
                    class="side-by-side raw-comparison"
                  >
                    <div v-for="version in ['old', 'new']" :key="version">
                      <strong
                        >{{ version === 'old' ? '旧版' : '新版' }} ·
                        {{ clause[version]?.number || '未匹配' }}</strong
                      >
                      <p v-if="diffs[clause.id]?.status === 'changed'">
                        <template
                          v-for="(part, i) in diffs[clause.id][version]"
                          :key="i"
                          ><mark v-if="part.changed" :class="version">{{
                            part.text
                          }}</mark
                          ><template v-else>{{ part.text }}</template></template
                        >
                      </p>
                      <p v-else>
                        {{ clause[version]?.text || '缺少对应侧条款' }}
                      </p>
                    </div>
                  </div>
                </details>
                <details class="source-details">
                  <summary>
                    审核记录 <small>{{ history.length }}</small>
                  </summary>
                  <p v-if="!history.length" class="muted">尚无审核操作记录。</p>
                  <div
                    v-for="entry in shownHistory"
                    :key="entry.id"
                    class="history-entry"
                  >
                    <strong>{{
                      actions[entry.action] || '审核操作'
                    }}</strong><small>{{ date(entry.at) }}</small>
                    <p v-if="entry.question">
                      {{ reasons[entry.question.reason]
                      }}<template v-if="entry.question.note"
                        >：{{ entry.question.note }}</template
                      >
                    </p>
                    <p v-if="entry.review_note">{{ entry.review_note }}</p>
                    <details
                      v-if="
                        entry.before?.summary &&
                        entry.before.summary !== entry.summary
                      "
                    >
                      <summary>查看此次文字修改</summary>
                      <p>修改前：{{ entry.before.summary }}</p>
                      <p>修改后：{{ entry.summary }}</p>
                    </details>
                  </div>
                  <button
                    v-if="history.length > 5"
                    class="text-button"
                    @click="historyExpanded = !historyExpanded"
                  >
                    {{ historyExpanded ? '收起' : '展开全部记录' }}
                  </button>
                </details>
                <ReviewPanel
                  ref="reviewPanel"
                  :item="selected"
                  :question="selectedQuestion"
                  :busy="busy || recheckBusy"
                  :editing="editing"
                  :error="errorTarget === selectedId ? saveError : ''"
                  :can-retry="!!retryJob"
                  :conflict="errorStatus === 409"
                  @approve="saveReview('approved')"
                  @save="
                    saveReview(
                      selected.status === 'needs_edit'
                        ? 'needs_edit'
                        : 'pending'
                    )
                  "
                  @undo="undo"
                  @edit="beginEdit"
                  @cancel="editing = false"
                  @retry="retryAction"
                  @reload="reloadLatest"
                  @question="submitQuestion"
                  @dirty="questionDirty = $event"
                />
              </article>
              <aside
                v-if="pdfOpen && source && sourceDocument"
                class="evidence-pane"
              >
                <div class="pane-title">
                  <h2>原文证据</h2>
                  <button class="text-button" @click="zoomDialog.showModal()">
                    <Maximize2 :size="14" />放大
                  </button>
                </div>
                <div class="source-choices">
                  <button
                    v-for="id in sourceChoices"
                    :key="id"
                    :class="{ chosen: sourceId === id }"
                    @click="selectSource(id)"
                  >
                    {{ result.sources[id].side === 'old' ? '旧' : '新' }}
                    {{ result.sources[id].number }}
                  </button>
                </div>
                <EvidencePreview
                  :item="sourceItem"
                  :side="source.side"
                  v-model:page="sourcePage"
                  :page-count="sourceDocument.page_count"
                  :range-label="sourceRange"
                  :document-url="
                    '/api/tasks/' + task.id + '/documents/' + source.document
                  "
                  expanded
                  @switch-side="switchSide"
                />
              </aside>
            </div>
          </template>
          <details class="analysis-meter">
            <summary>本次审核与分析用量</summary>
            <p v-if="result.evidence_inspection">原页核对：{{ result.evidence_inspection.native_pages }} 页原件，
              {{ result.evidence_inspection.native_tables }} 张结构化表格，{{ result.evidence_inspection.visual_pages }} 页视觉识别。
              {{ result.evidence_inspection.cache_reused ? '原页识别沿用相同原件的缓存。' : '' }}</p>
            <ul v-if="result.evidence_inspection?.warnings?.length"><li v-for="warning in result.evidence_inspection.warnings" :key="warning">{{ warning }}</li></ul>
            <p>
              阅读事件 {{ result.metrics?.interaction_actions || 0 }} 次 ·
              审核操作记录（含历史） {{ result.metrics?.review_actions || 0 }} 次 ·
              已提交文字改动 {{ result.metrics?.changed_characters || 0 }} 字符
            </p>
            <p>
              已记录 {{ result.usage?.length || 0 }} 次模型调用 · 输入
              {{ metering.input.toLocaleString() }} tokens · 输出
              {{ metering.output.toLocaleString() }} tokens · {{ result.model }}
            </p>
            <p>用量包含开发期间重试，不能直接作为一次稳定任务的成本。</p>
          </details>
        </template>
      </main>
    </div>
    <SourcePanel
      :open="materialsOpen"
      :task="task"
      :clauses="clauses"
      :result="result"
      @close="materialsOpen = false"
      @inspect="inspectFromSource"
    />
    <PresentationExport ref="presentationExport" :task="task" :result="result" />
    <dialog
      ref="questionList"
      class="side-dialog"
      aria-label="我的疑问"
      @cancel.prevent="closeQuestions"
      @click.self="closeQuestions"
    >
      <div class="drawer-content">
        <header class="drawer-header">
          <div>
            <h2>我的疑问</h2>
            <p>
              {{ openQuestions.length }} 项未处理 · 与 AI 待核对事项分别管理
            </p>
          </div>
          <button
            class="icon-button"
            aria-label="关闭我的疑问"
            @click="closeQuestions"
          >
            <X :size="21" />
          </button>
        </header>
        <div class="drawer-body">
          <label class="checkbox-label"
            ><input v-model="showClosed" type="checkbox" />包含已关闭疑问</label
          >
          <div v-if="saveError" class="action-error" role="alert">
            <CircleAlert :size="17" />
            <div>
              {{ saveError
              }}<button
                v-if="retryJob"
                class="text-button"
                :disabled="busy"
                @click="retryAction"
              >
                重试保存</button
              ><button
                v-if="errorStatus === 409"
                class="text-button"
                @click="reloadLatest"
              >
                重新加载并核对
              </button>
            </div>
          </div>
          <p v-if="!displayedQuestions.length" class="empty">
            当前没有未处理疑问。可以在具体解读中点击“提出疑问”记录问题。
          </p>
          <section
            v-for="q in displayedQuestions"
            :key="q.id"
            class="question-item"
          >
            <small :class="{ amber: q.status === 'open' }"
              >{{ q.status === 'open' ? '未处理' : '已关闭' }} ·
              {{ date(q.updated_at) }}</small
            >
            <h3>
              {{
                conclusions.find((c) => c.id === q.conclusion_id)?.title ||
                '历史解读事项'
              }}
            </h3>
            <p>{{ reasons[q.reason] }}</p>
            <p v-if="q.note">{{ q.note }}</p>
            <div class="question-actions">
              <button
                class="text-button"
                :disabled="busy"
                @click="inspectQuestion(q)"
              >
                查看解读 <ArrowUpRight :size="14" /></button
              ><template v-if="q.status === 'open'"
                ><button class="text-button" :disabled="busy || !!retryJob" @click="inspectReanalysis(q)">AI 复核</button
                ><button
                  class="text-button"
                  :disabled="busy || !!retryJob"
                  @click="amendQuestion(q)"
                >
                  补充或修改</button
                ><button
                  class="text-button"
                  :disabled="busy || !!retryJob"
                  @click="closeQuestion(q)"
                >
                  关闭疑问
                </button></template
              >
            </div>
          </section>
        </div>
        <footer class="drawer-footer">
          <small>关闭疑问后回到未审核，确认须单独完成</small
          ><button class="button secondary" @click="closeQuestions">
            返回研读
          </button>
        </footer>
      </div>
    </dialog>
    <dialog
      ref="zoomDialog"
      class="zoom-dialog"
      aria-label="放大原文"
      @click.self="zoomDialog.close()"
    >
      <template v-if="source && sourceDocument"
        ><header class="drawer-header">
          <h2>原文预览</h2>
          <button
            class="icon-button"
            aria-label="关闭原文预览"
            @click="zoomDialog.close()"
          >
            <X :size="21" />
          </button>
        </header>
        <EvidencePreview
          :item="sourceItem"
          :side="source.side"
          v-model:page="sourcePage"
          :page-count="sourceDocument.page_count"
          :range-label="sourceRange"
          :document-url="
            '/api/tasks/' + task.id + '/documents/' + source.document
          "
          expanded
          @switch-side="switchSide"
      /></template>
    </dialog>
    <div v-if="notice" class="toast" role="status" aria-live="polite">
      {{ notice }}
    </div>
  </div>
</template>
