import { computed, onMounted, onUnmounted, ref } from 'vue'

export async function request(url, options = {}) {
  const response = await fetch(url, options)
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    const error = new Error(
      typeof body.detail === 'string' ? body.detail : '保存未完成，请重试。'
    )
    error.status = response.status
    throw error
  }
  return response.json()
}

export function useInterpretation(taskId, autoStart, changed) {
  const result = ref({ status: 'loading' })
  const configured = ref(false)
  const loadingError = ref('')
  const busy = ref(false)
  const saveError = ref('')
  const errorStatus = ref(0)
  const errorTarget = ref('')
  const retryJob = ref(null)
  const api = '/api/tasks/' + taskId + '/interpretation'
  const conclusions = computed(() => (result.value.conclusions || []).map(item => ({ ...item, ...item.reviewed_fields })))
  const questions = computed(() => result.value.questions || [])
  const openQuestions = computed(() =>
    questions.value.filter((q) => q.status === 'open')
  )
  const total = computed(
    () =>
      conclusions.value.filter((c) => c.classification !== 'editorial').length
  )
  const approved = computed(
    () =>
      conclusions.value.filter(
        (c) => c.classification !== 'editorial' && c.status === 'approved'
      ).length
  )
  let timer,
    disposed = false,
    measured = false

  async function load() {
    clearTimeout(timer)
    try {
      const value = await request(api)
      if (disposed) return false
      result.value = value
      loadingError.value = ''
      if (value.status === 'ready' && !measured) {
        measured = true
        record('overview_open')
      }
      if (
        value.status === 'running' ||
        value.summary_refresh_status === 'running' ||
        (value.reanalyses || []).some(job => job.status === 'running')
      )
        timer = setTimeout(poll, 2500)
      changed?.(value)
      return true
    } catch (error) {
      if (!disposed)
        loadingError.value = error.message || '读取未完成，请重试。'
      return false
    }
  }
  function poll() {
    if (busy.value || retryJob.value) timer = setTimeout(poll, 2500)
    else load()
  }
  async function start() {
    busy.value = true
    try {
      await request(api, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      })
      await load()
    } catch (error) {
      loadingError.value = error.message
    } finally {
      busy.value = false
    }
  }
  async function record(action, target = '') {
    if (result.value.status !== 'ready') return
    try {
      await request(api + '/events', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ run_id: result.value.run_id, action, target }),
      })
    } catch {
      /* Reading telemetry never blocks or changes a saved review. */
    }
  }
  async function refreshOverview() {
    try {
      await request(api + '/overview', { method: 'POST' })
      result.value.summary_refresh_status = 'running'
      timer = setTimeout(poll, 1500)
    } catch (error) {
      if (error.status === 409) timer = setTimeout(poll, 1500)
      else
        result.value.summary_refresh_error =
          '概览更新未完成，已保存的解读继续保留。可稍后重试。'
    }
  }
  async function execute(job) {
    if (busy.value) return false
    busy.value = true
    errorTarget.value = job.target
    saveError.value = ''
    errorStatus.value = 0
    retryJob.value = job
    try {
      const updated = await request(job.url, {
        method: job.method,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(job.body),
      })
      const { review_state, ...item } = updated
      result.value.conclusions = conclusions.value.map((c) =>
        c.id === item.id ? item : c
      )
      if (review_state) Object.assign(result.value, review_state)
      retryJob.value = null
      changed?.(result.value)
      if (
        job.refreshOverview &&
        result.value.summary_needs_refresh &&
        result.value.summary_refresh_status !== 'running'
      )
        refreshOverview()
      return true
    } catch (error) {
      errorStatus.value = error.status || 0
      saveError.value =
        error.status === 409
          ? error.message
          : error.status === 422
            ? error.message
            : '保存未确认，原状态与本地草稿已保留。请重试。'
      if (error.status && error.status < 500) retryJob.value = null
      return false
    } finally {
      busy.value = false
    }
  }
  function submit(id, payload, kind = 'review') {
    const item = conclusions.value.find((c) => c.id === id)
    return execute({
      target: id,
      kind,
      refreshOverview:
        kind === 'review' &&
        ((payload.summary !== undefined &&
          payload.summary.trim() !== (item.reviewed_summary ?? item.summary)) ||
          (payload.review_note !== undefined &&
            payload.review_note !== (item.review_note || ''))),
      method: kind === 'question' ? 'POST' : 'PATCH',
      url:
        api + '/conclusions/' + id + (kind === 'question' ? '/question' : ''),
      body: {
        run_id: result.value.run_id,
        revision: item.revision,
        request_id: crypto.randomUUID(),
        ...payload,
      },
    })
  }
  async function reloadConflict() {
    const ok = await load()
    if (ok) {
      saveError.value = ''
      errorStatus.value = 0
    }
    return ok
  }
  onMounted(async () => {
    try {
      configured.value = (
        await request('/api/interpretation/config')
      ).configured
    } catch {
      /* Existing results can still be read. */
    }
    await load()
    if (autoStart && configured.value && result.value.status === 'not_started')
      start()
  })
  onUnmounted(() => {
    disposed = true
    clearTimeout(timer)
  })
  return {
    result,
    configured,
    loadingError,
    busy,
    saveError,
    errorStatus,
    errorTarget,
    retryJob,
    conclusions,
    questions,
    openQuestions,
    total,
    approved,
    load,
    start,
    record,
    refreshOverview,
    submit,
    retry: () =>
      retryJob.value ? execute(retryJob.value) : Promise.resolve(false),
    reloadConflict,
  }
}
