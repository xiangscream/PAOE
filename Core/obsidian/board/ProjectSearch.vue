<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'

interface Hit {
  title: string
  locator: string
  vault_path: string | null
  availability: string
  sections: { line?: number; snippet?: string }[]
}
type SearchMode = 'lexical' | 'semantic' | 'hybrid'
interface Reply { complete: boolean; results: Hit[] }

const modes: Record<SearchMode, string> = {
  lexical: '关键词', semantic: '语义', hybrid: '综合',
}

const props = defineProps<{
  search: (query: string, mode: SearchMode) => Promise<Reply>
  openDocument: (path: string, line?: number) => Promise<void>
}>()
const query = ref('')
function excerpt(source=''){
  return source.replace(/^@@[^\n]*?@@\s*(?:\([^)]*\))?\s*/, '')
    .replace(/\[([^\]]+)\]\([^)]+\)/g,'$1').replace(/\*\*|^#+\s/gm,'')
}
const searched = ref('')
const mode = ref<SearchMode>('lexical')
const searchedMode = ref<SearchMode>('lexical')
const reply = ref<Reply | null>(null)
const pending = ref(false)
const error = ref('')
const openError = ref('')
let generation = 0

onBeforeUnmount(() => { generation++ })

async function submit() {
  const term = query.value.trim()
  if (!term) return
  const request = ++generation
  searched.value = term
  searchedMode.value = mode.value
  pending.value = true
  error.value = ''
  openError.value = ''
  reply.value = null
  try {
    const result = await props.search(term, searchedMode.value)
    if (request === generation) reply.value = result
  } catch (issue) {
    if (request === generation) error.value = issue instanceof Error ? issue.message : String(issue)
  } finally {
    if (request === generation) pending.value = false
  }
}

async function open(hit: Hit, line?: number) {
  if (!hit.vault_path || hit.availability !== 'local') return
  openError.value = ''
  try {
    await props.openDocument(hit.vault_path, line)
  } catch (issue) {
    openError.value = issue instanceof Error ? issue.message : String(issue)
  }
}
</script>

<template>
  <section class="paoe-paper paoe-search" aria-label="搜索当前项目库">
    <form class="paoe-search-form" @submit.prevent="submit">
      <input v-model="query" type="search" aria-label="关键词" placeholder="文件名或正文关键词" />
      <select v-model="mode" aria-label="搜索模式">
        <option v-for="(label, key) in modes" :key="key" :value="key">{{ label }}</option>
      </select>
      <button class="paoe-key paoe-file-key" type="submit" :disabled="!query.trim()"><span>搜索</span></button>
    </form>
    <p v-if="mode !== 'lexical'">语义匹配范围取决于当前项目已有的向量索引。</p>
    <p v-if="pending" role="status">正在用{{ modes[searchedMode] }}搜索“{{ searched }}”…</p>
    <p v-else-if="error" role="alert">搜索不可用 · {{ error }}</p>
    <template v-else-if="reply">
      <p v-if="!reply.complete" role="status">部分索引来源不可用，以下为已返回的结果。</p>
      <p v-if="!reply.results.length">“{{ searched }}”在{{ modes[searchedMode] }}模式下没有匹配结果。</p>
      <p v-if="openError" role="alert">{{ openError }}</p>
      <small>本库 · {{reply.results.length}} 条结果</small><ol class="paoe-hits">
        <li v-for="hit in reply.results" :key="hit.vault_path || hit.locator">
          <button v-if="hit.availability === 'local' && hit.vault_path" class="paoe-link"
            @click="open(hit, hit.sections[0]?.line)">{{ hit.title }} ↗</button>
          <strong v-else>{{ hit.title }}</strong>
          <small>{{ hit.vault_path || hit.locator }}</small>
          <small v-if="hit.availability !== 'local' || !hit.vault_path">索引记录存在，当前库原文不可用。</small>
          <div v-for="(section, index) in hit.sections" :key="index" class="paoe-search-snippet">
            <button v-if="section.line && hit.vault_path && hit.availability === 'local'"
              class="paoe-link" @click="open(hit, section.line)">第 {{ section.line }} 行 ↗</button>
            <p>{{ excerpt(section.snippet) }}</p>
          </div>
        </li>
      </ol>
    </template>
  </section>
</template>