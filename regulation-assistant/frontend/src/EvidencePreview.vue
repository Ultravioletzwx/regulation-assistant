<script setup>
import { computed, ref, watch } from 'vue'
import { ArrowUpRight, ChevronLeft, ChevronRight } from 'lucide-vue-next'

const props = defineProps({
  item: { type: Object, required: true },
  side: { type: String, required: true },
  pageCount: { type: Number, required: true },
  rangeLabel: { type: String, required: true },
  documentUrl: { type: String, required: true },
  expanded: Boolean,
})
const emit = defineEmits(['switch-side'])
const page = defineModel('page', { type: Number, required: true })
const source = computed(() => props.item[props.side])
const pageUrl = computed(() => props.documentUrl + '/pages/' + page.value)
const paper = ref(null)
const pageInput = ref(page.value)
const imageFailed = ref(false)

watch(pageUrl, () => {
  pageInput.value = page.value
  imageFailed.value = false
  paper.value?.scrollTo(0, 0)
})

function jumpToPage() {
  if (Number.isInteger(pageInput.value) && pageInput.value >= 1 && pageInput.value <= props.pageCount) {
    page.value = pageInput.value
  }
}
</script>

<template>
  <div class="source-tabs">
    <button v-for="version in ['old','new']" :key="version" type="button" :disabled="!item[version]"
      :class="{chosen:side===version}" :aria-pressed="side===version" @click="emit('switch-side', version)">
      {{ version==='old' ? '旧版 PDF' : '新版 PDF' }}
    </button>
  </div>
  <div class="source-file" :title="source.filename">{{ source.filename }}</div>
  <div class="evidence-range">
    <span>条款摘录 {{ rangeLabel }}</span>
    <button v-if="page!==source.page" class="text-button" type="button" @click="page=source.page">回到起页</button>
  </div>
  <div ref="paper" class="paper">
    <img v-if="!imageFailed" :key="pageUrl" :src="pageUrl" :alt="'原文 PDF 第 '+page+' 页'" @error="imageFailed=true">
    <p v-else class="empty small" role="status">预览加载失败，可打开 PDF 原页。</p>
  </div>
  <div class="paper-nav">
    <button class="icon-button" type="button" aria-label="PDF 上一页" :disabled="page<=1" @click="page--"><ChevronLeft :size="17"/></button>
    <form v-if="expanded" class="pdf-jump" @submit.prevent="jumpToPage">
      <label>页码<input v-model.number="pageInput" type="number" inputmode="numeric" :min="1" :max="pageCount" required></label>
      <span>/ {{ pageCount }} 页</span>
      <button class="button quiet" type="submit">跳转</button>
    </form>
    <span v-else>第 {{ page }} / {{ pageCount }} 页</span>
    <button class="icon-button" type="button" aria-label="PDF 下一页" :disabled="page>=pageCount" @click="page++"><ChevronRight :size="17"/></button>
  </div>
  <a class="text-button open-pdf" :href="documentUrl+'#page='+page" target="_blank" rel="noopener">打开 PDF 原页 <ArrowUpRight :size="15"/></a>
</template>
