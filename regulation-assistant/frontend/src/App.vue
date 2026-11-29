<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import {
  ArrowRight,
  CircleAlert,
  FileText,
  FlaskConical,
  Layers3,
  LoaderCircle,
  Plus,
  RefreshCw,
  X,
} from 'lucide-vue-next'
import InterpretationView from './InterpretationView.vue'
import { request } from './useInterpretation'

const tasks = ref([]),
  active = ref(null),
  clauses = ref([]),
  sample = ref({}),
  error = ref(''),
  busy = ref(false)
const createDialog = ref(null),
  createError = ref(''),
  autoTask = ref(''),
  dirty = ref(false)
const form = ref(initialForm()),
  files = ref({ old: [], new: [], workbook: [], template: [] })
const scopes = {
  mpdb: 'C-IASI MPDB · 自动定位',
  side_impact: 'C-IASI 侧面碰撞 · 自动定位',
  roof_strength: 'C-IASI 顶压（车顶强度）· 自动定位',
  manual: '指定 PDF 页码',
}
let timer, listTimer
function initialForm() {
  return {
    title: '',
    old_version: '',
    new_version: '',
    scope: 'mpdb',
    condition: 'MPDB',
    old_pages: '',
    new_pages: '',
    old_sections: '',
    new_sections: '',
  }
}
const activeStatus = computed(() =>
  active.value?.status === 'failed'
    ? '资料处理未完成'
    : '正在解析与对齐法规资料'
)
function label(task) {
  if (task.status !== 'ready')
    return { running: '资料处理中', failed: '处理未完成', draft: '待处理' }[
      task.status
    ]
  if (
    task.interpretation_total &&
    task.interpretation_approved === task.interpretation_total
  )
    return '解读审核完成'
  return (
    {
      not_started: '待解读',
      running: 'AI 解读中',
      ready: '待审核',
      failed: '解读未完成',
    }[task.interpretation_status] || '待解读'
  )
}
async function refresh() {
  clearTimeout(listTimer)
  tasks.value = await request('/api/tasks')
  if (
    !active.value &&
    tasks.value.some(
      (t) => t.status === 'running' || t.interpretation_status === 'running'
    )
  )
    listTimer = setTimeout(
      () =>
        refresh().catch((e) => {
          error.value = e.message
        }),
      3000
    )
}
async function openTask(id, preserveQuery = false) {
  if (dirty.value) {
    error.value = '当前有未保存的修改，请先保存或取消。'
    return
  }
  clearTimeout(timer)
  clearTimeout(listTimer)
  error.value = ''
  try {
    const task = await request('/api/tasks/' + id)
    active.value = task
    if (!preserveQuery) window.history.replaceState({}, '', '?task=' + id)
    if (task.status === 'ready')
      clauses.value = await request('/api/tasks/' + id + '/changes')
    else if (task.status === 'running')
      timer = setTimeout(() => openTask(id, true), 1200)
  } catch (e) {
    error.value = e.message
  }
}
async function home() {
  if (dirty.value) return
  clearTimeout(timer)
  active.value = null
  clauses.value = []
  window.history.replaceState({}, '', location.pathname)
  try {
    await refresh()
  } catch (e) {
    error.value = e.message
  }
}
function updated(value) {
  if (!active.value || !value.conclusions) return
  const reviewable = value.conclusions.filter(
    (c) => (c.reviewed_fields?.classification ?? c.classification) !== 'editorial'
  )
  const fields = {
    interpretation_status: value.status,
    interpretation_total: reviewable.length,
    interpretation_approved: reviewable.filter((c) => c.status === 'approved')
      .length,
  }
  Object.assign(active.value, fields)
  tasks.value = tasks.value.map((t) =>
    t.id === active.value.id ? { ...t, ...fields } : t
  )
}
async function openSample() {
  if (sample.value.pilot_task_id) return openTask(sample.value.pilot_task_id)
  busy.value = true
  error.value = ''
  try {
    const task = await request(
      '/api/sample?with_references=true' +
        (sample.value.workbook_available ? '&with_workbook=true' : ''),
      { method: 'POST' }
    )
    autoTask.value = task.id
    await openTask(task.id)
    await refresh()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
function showCreate() {
  createDialog.value.querySelectorAll('input[type=file]').forEach((input) => {
    input.value = ''
  })
  form.value = initialForm()
  files.value = { old: [], new: [], workbook: [], template: [] }
  createError.value = ''
  createDialog.value.showModal()
}
function selectFiles(role, event) {
  files.value[role] = [...event.target.files]
}
async function create() {
  if (busy.value) return
  createError.value = ''
  const values = {
    ...form.value,
    title: form.value.title.trim(),
    new_version: form.value.new_version.trim(),
    old_version: form.value.old_version.trim(),
  }
  if (!values.title || !values.new_version || !files.value.new.length) {
    createError.value = '请填写任务名称、新版版次，并选择新版 PDF。'
    return
  }
  if (files.value.old.length && !values.old_version) {
    createError.value = '上传旧版资料时，请填写旧版版次。'
    return
  }
  values.condition =
    values.scope === 'mpdb'
      ? 'MPDB'
      : values.scope === 'side_impact'
        ? '侧面碰撞'
        : values.scope === 'roof_strength' ? '顶压（车顶强度）' : values.condition
  const body = new FormData()
  body.append('metadata', JSON.stringify(values))
  for (const side of ['old', 'new'])
    for (const file of files.value[side]) body.append(side + '_pdf', file)
  for (const role of ['workbook', 'template'])
    if (files.value[role][0]) body.append(role, files.value[role][0])
  busy.value = true
  try {
    const task = await request('/api/tasks', { method: 'POST', body })
    autoTask.value = task.id
    createDialog.value.close()
    await openTask(task.id)
    await refresh()
  } catch (e) {
    createError.value = e.message
  } finally {
    busy.value = false
  }
}
async function retryParsing() {
  try {
    await request('/api/tasks/' + active.value.id + '/analyze', {
      method: 'POST',
    })
    await openTask(active.value.id, true)
  } catch (e) {
    error.value = e.message
  }
}
onMounted(async () => {
  try {
    await refresh()
    sample.value = await request('/api/sample')
    const id = new URLSearchParams(location.search).get('task')
    if (id) await openTask(id, true)
  } catch (e) {
    error.value = e.message
  }
})
onUnmounted(() => {
  clearTimeout(timer)
  clearTimeout(listTimer)
})
</script>

<template>
  <InterpretationView
    v-if="active?.status === 'ready'"
    :key="active.id"
    :task="active"
    :clauses="clauses"
    :auto-start="autoTask === active.id"
    @home="home"
    @updated="updated"
    @dirty="dirty = $event"
  />
  <div v-else class="shell">
    <aside class="sidebar">
      <button class="brand" @click="home">
        <span class="brand-mark"><Layers3 :size="20" /></span>法规研析
      </button>
      <div class="workspace">
        <strong>被动安全工作空间</strong><span>法规研读与工程审核</span>
      </div>
      <button class="nav active" @click="home">
        <span><Layers3 :size="17" />解读项目</span>
      </button>
      <div class="side-foot">
        <small>车内乘员被动安全<br />本地工作台</small>
      </div>
    </aside>
    <div class="workspace-main">
      <header class="topbar">
        <div class="topbar-title">
          <strong>法规研析</strong><span>被动安全工作台</span>
        </div>
        <div class="top-actions">工作空间</div>
      </header>
      <main class="content project-page">
        <div v-if="error" class="action-error" role="alert">
          <CircleAlert :size="18" /><span>{{ error }}</span
          ><button
            class="icon-button"
            aria-label="关闭提示"
            @click="error = ''"
          >
            <X :size="17" />
          </button>
        </div>
        <section v-if="active" class="analysis-state">
          <h1>{{ active.title }}</h1>
          <h2>{{ activeStatus }}</h2>
          <p>
            <LoaderCircle
              v-if="active.status === 'running'"
              class="spin"
              :size="18"
            />{{ active.progress }}
          </p>
          <button
            v-if="active.status === 'failed'"
            class="button primary"
            @click="retryParsing"
          >
            <RefreshCw :size="16" />重新处理</button
          ><button class="text-button" @click="home">返回项目列表</button>
        </section>
        <template v-else
          ><div class="page-title">
            <div>
              <h1>法规解读项目</h1>
              <p class="theme-summary">
                从整体修订进入工程主题，核对依据并完成审核。
              </p>
            </div>
            <div class="project-actions">
              <button
                v-if="sample.available"
                class="button quiet"
                :disabled="busy"
                @click="openSample"
              >
                <FlaskConical :size="16" />MPDB 示例</button
              ><button class="button primary" @click="showCreate">
                <Plus :size="17" />新建解读
              </button>
            </div>
          </div>
          <div v-if="!tasks.length" class="empty project-empty">
            <FileText :size="30" />
            <h2>开始第一次法规研读</h2>
            <p>新建项目上传新旧版法规，或打开本地 MPDB 示例。</p>
          </div>
          <div v-else class="project-table-wrap">
            <table class="project-table">
              <thead>
                <tr>
                  <th>解读项目</th>
                  <th>对比版次</th>
                  <th>状态</th>
                  <th>审核进度</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="task in tasks" :key="task.id">
                  <td>
                    <button class="project-title" @click="openTask(task.id)">
                      {{ task.title }}</button><small
                      >{{ task.condition }} ·
                      {{
                        new Date(task.created_at).toLocaleDateString('zh-CN', {
                          timeZone: 'Asia/Shanghai',
                        })
                      }}</small
                    >
                  </td>
                  <td>
                    {{ task.old_version || '新版摘录' }} →
                    {{ task.new_version }}
                  </td>
                  <td>
                    <span class="task-status">{{ label(task) }}</span>
                  </td>
                  <td>
                    {{
                      task.interpretation_total
                        ? task.interpretation_approved +
                          ' / ' +
                          task.interpretation_total +
                          ' 项'
                        : '—'
                    }}
                  </td>
                  <td>
                    <button
                      class="icon-button"
                      :aria-label="'打开 ' + task.title"
                      @click="openTask(task.id)"
                    >
                      <ArrowRight :size="19" />
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>
      </main>
    </div>
  </div>
  <dialog
    ref="createDialog"
    class="create-dialog"
    aria-label="新建解读"
    @cancel.prevent="!busy && createDialog.close()"
    @click.self="!busy && createDialog.close()"
  >
    <form @submit.prevent="create">
      <header class="drawer-header">
        <div>
          <h2>新建法规解读</h2>
          <p>上传资料，选择工况与对比范围</p>
        </div>
        <button
          type="button"
          class="icon-button"
          aria-label="关闭新建解读"
          :disabled="busy"
          @click="createDialog.close()"
        >
          <X :size="21" />
        </button>
      </header>
      <div class="drawer-body create-fields">
        <label
          >任务名称<input
            v-model="form.title"
            maxlength="110"
            placeholder="例如：MPDB 新旧规程解读"
            required /></label
        ><label
          >对比范围<select v-model="form.scope">
            <option v-for="(label, key) in scopes" :key="key" :value="key">
              {{ label }}
            </option>
          </select></label
        >
        <div class="form-columns">
          <label
            >旧版版次<input
              v-model="form.old_version"
              maxlength="48"
              placeholder="例如：2023 原版" /></label
          ><label
            >新版版次<input
              v-model="form.new_version"
              maxlength="48"
              placeholder="例如：2026"
              required
          /></label>
        </div>
        <label
          >旧版 PDF <small>（可选）</small
          ><input
            type="file"
            accept=".pdf"
            :multiple="form.scope !== 'manual'"
            @change="selectFiles('old', $event)" /></label
        ><label
          >新版 PDF<input
            type="file"
            accept=".pdf"
            :multiple="form.scope !== 'manual'"
            required
            @change="selectFiles('new', $event)" /></label
        ><small>自动定位支持每侧多份PDF；指定页码时每侧接受一份PDF。</small
        ><template v-if="form.scope === 'manual'"
          ><label>工况名称<input v-model="form.condition" required /></label>
          <div class="form-columns">
            <label
              >旧版物理页码范围<input
                v-model="form.old_pages"
                placeholder="12-24" /></label
            ><label
              >新版物理页码范围<input
                v-model="form.new_pages"
                placeholder="130-150"
                required
            /></label></div>
          <div class="form-columns">
            <label>旧版条款范围（选填）<input v-model="form.old_sections" placeholder="如 2、3" /></label>
            <label>新版条款范围（选填）<input v-model="form.new_sections" placeholder="如 G.1、4.4.1" /></label>
          </div><small>页码与条款范围同时生效；子条款自动包含，其他同页章节不纳入比较。</small
        ></template>
        <details class="source-details">
          <summary>附加历史流程资料（选填）</summary>
          <p class="muted">
            此处资料供历史流程导出使用；AI 解读成果使用工作台内的专用送审模板。
          </p>
          <label
            >工况 XLSX<input
              type="file"
              accept=".xlsx"
              @change="selectFiles('workbook', $event)" /></label
          ><label
            >送审 PPTX 模板<input
              type="file"
              accept=".pptx"
              @change="selectFiles('template', $event)"
          /></label>
        </details>
        <p v-if="createError" class="form-error" role="alert">
          {{ createError }}
        </p>
      </div>
      <footer class="drawer-footer">
        <small>成功解析后进入 AI 研读工作台</small
        ><button class="button primary" type="submit" :disabled="busy">
          <LoaderCircle v-if="busy" :size="16" class="spin" />{{
            busy ? '正在创建…' : '创建并解析'
          }}
        </button>
      </footer>
    </form>
  </dialog>
</template>
