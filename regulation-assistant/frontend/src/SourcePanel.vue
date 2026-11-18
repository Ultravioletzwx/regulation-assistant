<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import {
  ArrowDownToLine,
  ArrowUpRight,
  FileText,
  LoaderCircle,
  Search,
  X,
} from 'lucide-vue-next'
import EvidencePreview from './EvidencePreview.vue'
import { request } from './useInterpretation'

const props = defineProps({
  open: Boolean,
  task: Object,
  clauses: Array,
  result: Object,
})
const emit = defineEmits(['close', 'inspect'])
const dialog = ref(null),
  tab = ref('documents'),
  query = ref(''),
  selectedId = ref(null)
const side = ref('new'),
  page = ref(1),
  trace = ref(null),
  error = ref(''),
  downloading = ref('')
const selected = computed(() =>
  props.clauses.find((c) => c.id === selectedId.value)
)
const doc = computed(() =>
  props.task.documents.find(
    (d) => d.id === selected.value?.[side.value]?.document
  )
)
const visible = computed(() => {
  const term = query.value.trim().toLowerCase()
  return props.clauses.filter(
    (c) =>
      !term ||
      [c.topic, c.old?.number, c.new?.number, c.old?.text, c.new?.text].some(
        (t) => t?.toLowerCase().includes(term)
      )
  )
})
const related = computed(() => {
  const ids = new Set(
    (props.result.findings || [])
      .filter((f) => f.unit_ids.includes(selectedId.value))
      .map((f) => f.id)
  )
  return (props.result.conclusions || []).filter((c) =>
    c.member_ids.some((id) => ids.has(id))
  )
})
const materialHistory = computed(() => [
  ...(props.task.workbook_history || []),
  ...(props.task.template_history || []),
])
const history = computed(() =>
  [
    ...(trace.value?.pair_history || []).map((e) => ({
      ...e,
      label: '人工配对',
      from: e.old?.old?.number,
      to: e.new?.new?.number,
    })),
    ...(trace.value?.unpair_history || []).map((e) => ({
      ...e,
      label: '解除配对',
      from: e.original?.old?.number,
      to: e.original?.new?.number,
    })),
  ].sort((a, b) => String(b.at).localeCompare(String(a.at)))
)
const url = (id) => '/api/tasks/' + props.task.id + '/documents/' + id
function choose(item) {
  selectedId.value = item.id
  side.value = item.new ? 'new' : 'old'
  page.value = item[side.value].page
}
function switchSide(value) {
  if (selected.value?.[value]) {
    side.value = value
    page.value = selected.value[value].page
  }
}
function range(item) {
  return `第 ${item.page}${item.end_page !== item.page ? '–' + item.end_page : ''} 页`
}
function date(value) {
  return value
    ? new Date(value).toLocaleString('zh-CN', {
        timeZone: 'Asia/Shanghai',
        hour12: false,
      })
    : '时间未记录'
}
async function loadHistory() {
  if (trace.value) return
  try {
    trace.value = await request('/api/tasks/' + props.task.id + '/trace')
  } catch (e) {
    error.value = e.message
  }
}
async function download(kind) {
  downloading.value = kind
  error.value = ''
  try {
    const response = await fetch(
      '/api/tasks/' + props.task.id + '/exports/' + kind,
      { method: 'POST' }
    )
    if (!response.ok) {
      const data = await response.json().catch(() => ({}))
      throw new Error(data.detail || '下载未完成，请重试。')
    }
    const blobUrl = URL.createObjectURL(await response.blob())
    const a = document.createElement('a')
    a.href = blobUrl
    a.download = '历史条款导出.' + (kind === 'brief' ? 'pptx' : 'xlsx')
    a.click()
    setTimeout(() => URL.revokeObjectURL(blobUrl), 1000)
  } catch (e) {
    error.value = e.message
  } finally {
    downloading.value = ''
  }
}
watch(
  () => props.open,
  async (value) => {
    await nextTick()
    if (value && !dialog.value.open) dialog.value.showModal()
    else if (!value && dialog.value.open) dialog.value.close()
  }
)
watch(tab, (value) => {
  if (value === 'history') loadHistory()
})
</script>

<template>
  <dialog
    ref="dialog"
    class="side-dialog source-dialog"
    aria-label="资料与溯源"
    @cancel.prevent="emit('close')"
    @click.self="emit('close')"
  >
    <div class="drawer-content">
      <header class="drawer-header">
        <div>
          <h2>资料与溯源</h2>
          <p>查看法规原件、条款覆盖和历史记录</p>
        </div>
        <button
          class="icon-button"
          aria-label="关闭资料与溯源"
          @click="emit('close')"
        >
          <X :size="21" />
        </button>
      </header>
      <nav class="drawer-tabs" aria-label="溯源分类">
        <button
          :class="{ chosen: tab === 'documents' }"
          @click="tab = 'documents'"
        >
          来源文件</button
        ><button :class="{ chosen: tab === 'index' }" @click="tab = 'index'">
          全量条款索引</button
        ><button
          :class="{ chosen: tab === 'history' }"
          @click="tab = 'history'"
        >
          历史记录
        </button>
      </nav>
      <div class="drawer-body">
        <p v-if="error" class="form-error" role="alert">{{ error }}</p>
        <template v-if="tab === 'documents'">
          <section class="material-section">
            <h3>已归档资料</h3>
            <a
              v-for="file in task.documents"
              :key="file.id"
              class="document-link"
              :href="url(file.id)"
              target="_blank"
              rel="noopener"
              ><FileText :size="19" /><span
                >{{ file.name
                }}<small
                  >{{
                    {
                      old: '旧版法规',
                      new: '新版法规',
                      reference_old: '旧版参考资料',
                      reference_new: '新版参考资料',
                      workbook: '工况表',
                      template: '历史送审模板',
                    }[file.role]
                  }}<template v-if="file.page_count">
                    · {{ file.page_count }} 页</template
                  ></small
                ></span
              ><ArrowUpRight :size="15"
            /></a>
          </section>
          <section class="material-section">
            <h3>解读覆盖</h3>
            <p v-if="result.coverage">
              {{ result.coverage.analyzed_units }} /
              {{ result.coverage.units }}
              个条款单元已分析。查看全量索引，可按条款号或原文关键词定位。
            </p>
            <p v-else>资料解析已完成，生成 AI 解读后可查看分析覆盖。</p>
            <button class="text-button" @click="tab = 'index'">
              查看全量条款索引 <ArrowUpRight :size="14" />
            </button>
          </section>
          <section class="material-section">
            <h3>引用与证据缺口</h3>
            <p>
              引用附件、未覆盖的章节及公式抽取异常，保留在各项解读的“还需要核对”中。可从相关解读回查条款原页。
            </p>
          </section>
        </template>
        <template v-else-if="tab === 'index'">
          <label class="search-field"
            ><Search :size="17" /><input
              v-model="query"
              aria-label="搜索全量条款"
              placeholder="条款号、主题或原文关键词"
          /></label>
          <p class="index-count">
            {{ visible.length }} / {{ clauses.length }} 个条款单元 · 只读索引
          </p>
          <div class="clause-index">
            <button
              v-for="item in visible"
              :key="item.id"
              :class="{ chosen: selectedId === item.id }"
              @click="choose(item)"
            >
              <strong>{{ item.topic }}</strong><small
                >{{ item.old?.number || '未匹配旧版' }} →
                {{ item.new?.number || '未匹配新版' }}</small
              >
            </button>
            <p v-if="!visible.length" class="empty small">
              没有匹配的条款，请尝试其他关键词。
            </p>
          </div>
          <section v-if="selected" class="index-detail">
            <h3>{{ selected.topic }}</h3>
            <div v-if="related.length" class="related-links">
              <button
                v-for="item in related"
                :key="item.id"
                class="text-button"
                @click="emit('inspect', item.id)"
              >
                查看相关解读：{{ item.title }} <ArrowUpRight :size="14" />
              </button>
            </div>
            <div class="source-index-preview" v-if="doc">
              <EvidencePreview
                :item="selected"
                :side="side"
                v-model:page="page"
                :page-count="doc.page_count"
                :range-label="range(selected[side])"
                :document-url="url(doc.id)"
                expanded
                @switch-side="switchSide"
              />
            </div>
            <details class="source-details">
              <summary>两侧条款摘录</summary>
              <div
                v-for="version in ['old', 'new']"
                :key="version"
                class="raw-extract"
              >
                <strong
                  >{{ version === 'old' ? '旧版' : '新版' }} ·
                  {{ selected[version]?.number || '未匹配' }}</strong
                >
                <p>{{ selected[version]?.text || '缺少对应侧条款。' }}</p>
              </div>
            </details>
            <details class="source-details">
              <summary>历史条款审核信息</summary>
              <p>
                旧版记录：{{
                  {
                    approved: '人工确认',
                    needs_edit: '需核验',
                    pending: '未审核',
                  }[selected.status]
                }}。此状态不计入当前 AI 解读审核进度。
              </p>
              <p v-if="selected.reviewed_explanation">
                {{ selected.reviewed_explanation }}
              </p>
              <p v-if="selected.review_note">
                工程师记录：{{ selected.review_note }}
              </p>
              <p v-if="!selected.review_note">历史记录未填写备注。</p>
            </details>
          </section>
        </template>
        <template v-else>
          <section class="material-section">
            <h3>配对与解除配对历史</h3>
            <p class="muted">
              历史记录仅供追溯，当前 AI 解读使用独立审核状态。
            </p>
            <p v-if="!trace">正在读取…</p>
            <p v-else-if="!history.length" class="muted">
              本项目尚无人工配对或解除配对记录。
            </p>
            <div v-for="(entry, i) in history" :key="i" class="history-entry">
              <strong
                >{{ entry.label }}：{{ entry.from || '旧侧未匹配' }} →
                {{ entry.to || '新侧未匹配' }}</strong
              ><small>{{ date(entry.at) }}</small>
              <p
                v-if="
                  entry.original?.review_note ||
                  entry.old?.review_note ||
                  entry.new?.review_note
                "
              >
                {{
                  entry.original?.review_note ||
                  [entry.old?.review_note, entry.new?.review_note]
                    .filter(Boolean)
                    .join('；')
                }}
              </p>
            </div>
          </section>
          <section class="material-section">
            <h3>历史条款导出</h3>
            <p>
              沿用旧版条款审核数据，未包含当前 AI 解读的审核结果。PPT 与工况
              Excel 的新版导出本轮暂不升级。
            </p>
            <div class="legacy-downloads">
              <button
                v-for="(label, key) in {
                  diff: '历史差异清单',
                  conditions: '历史工况建议',
                  brief: '历史送审草稿',
                }"
                :key="key"
                class="button quiet"
                :disabled="!!downloading"
                @click="download(key)"
              >
                <LoaderCircle
                  v-if="downloading === key"
                  class="spin"
                  :size="15"
                /><ArrowDownToLine v-else :size="15" />{{ label }}
              </button>
            </div>
          </section>
          <section v-if="materialHistory.length" class="material-section">
            <h3>历史附加资料</h3>
            <a
              v-for="file in materialHistory"
              :key="file.id"
              class="document-link"
              :href="url(file.id)"
              target="_blank"
              rel="noopener"
              ><FileText :size="18" /><span
                >{{ file.name
                }}<small
                  >历史版本 ·
                  {{ file.role === 'workbook' ? '工况表' : '送审模板' }}</small
                ></span
              ><ArrowUpRight :size="15"
            /></a>
          </section>
        </template>
      </div>
      <footer class="drawer-footer">
        <small>审核请在对应的解读事项中完成</small
        ><button class="button secondary" @click="emit('close')">
          返回研读
        </button>
      </footer>
    </div>
  </dialog>
</template>
