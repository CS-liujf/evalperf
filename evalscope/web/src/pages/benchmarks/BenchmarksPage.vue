<script lang="ts" setup>
import { Pricetags } from '@vicons/ionicons-v5'
import {
  NAlert,
  NButton,
  NCard,
  NDivider,
  NEmpty,
  NFlex,
  NGi,
  NGrid,
  NIcon,
  NInput,
  NModal,
  NPagination,
  NSkeleton,
  NStatistic,
  NTag,
} from 'naive-ui'
import { type ComponentPublicInstance, computed, onBeforeUnmount, ref, watch } from 'vue'
import { api, format } from '../../api/client'
import type { BenchmarksResponse } from '../../api/generated/contracts'
import { renderMarkdown } from '../../domain/markdown/vditorWarmup'
import { dark } from '../../state'

type Category = 'llm' | 'vlm' | 'agent' | 'aigc'
type TabKey = 'all' | Category

interface BenchmarkItem {
  name: string
  pretty_name: string
  tags: string[]
  category: Category
  subset_list: string[]
  total_samples: number
  few_shot_num: number
  dataset_id: string
  paper_url: string | null
  metrics: string[]
  fullDescription: string
}

const CATEGORY_BADGE: Record<Category, { label: string; type: 'info' | 'warning' | 'error' | 'success' }> = {
  llm: { label: 'Text', type: 'info' },
  vlm: { label: 'VLM', type: 'warning' },
  agent: { label: 'Agent', type: 'error' },
  aigc: { label: 'AIGC', type: 'success' },
}
const PAGE_SIZE = 24
// Placeholder cards shown while the catalogue loads (one full page).
const SKELETON_CARDS = 8
// Tag placeholders shown in the filter row while the catalogue loads.
const TAG_SKELETONS = 18
const TABS: Array<{ key: TabKey; label: string }> = [
  { key: 'all', label: 'All' },
  { key: 'llm', label: 'Text' },
  { key: 'vlm', label: 'Multimodal' },
  { key: 'agent', label: 'Agent' },
  { key: 'aigc', label: 'AIGC' },
]

const items = ref<BenchmarkItem[]>([])
const loading = ref(false)
const error = ref('')
const tab = ref<TabKey>('all')
const search = ref('')
const debounced = ref('')
const selectedTags = ref<string[]>([])
const page = ref(1)
const detail = ref<BenchmarkItem | null>(null)
// Bridge the nullable detail entry to the modal's boolean show model.
const detailBool = computed({
  get: () => detail.value !== null,
  set: (value: boolean) => {
    if (!value) detail.value = null
  },
})
let controller: AbortController | undefined
let timer: ReturnType<typeof setTimeout> | undefined

function stripMarkdown(md: string): string {
  return md
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/\*\*(.+?)\*\*/g, '$1')
    .replace(/\*(.+?)\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/^[-*]\s+/gm, '')
    .replace(/^\d+\.\s+/gm, '')
    .trim()
}

function normalize(raw: NonNullable<BenchmarksResponse['text']>[number], fallback: Category): BenchmarkItem {
  const meta = (raw.meta ?? {}) as Record<string, unknown>
  const description = (raw.description as { en?: { full?: string } } | undefined)?.en?.full ?? ''
  return {
    name: raw.name,
    pretty_name: raw.pretty_name ?? String(meta.pretty_name ?? raw.name),
    tags: Array.isArray(raw.tags) ? raw.tags : Array.isArray(meta.tags) ? (meta.tags as string[]) : [],
    category: (raw.category ?? meta.category ?? fallback) as Category,
    subset_list: Array.isArray(raw.subset_list)
      ? raw.subset_list
      : Array.isArray(meta.subset_list)
        ? (meta.subset_list as string[])
        : [],
    total_samples: raw.total_samples ?? Number(meta.total_samples ?? 0),
    few_shot_num: raw.few_shot_num ?? Number(meta.few_shot_num ?? 0),
    dataset_id: raw.dataset_id ?? String(meta.dataset_id ?? ''),
    paper_url: raw.paper_url ?? null,
    metrics: raw.metrics ?? [],
    fullDescription: description,
  }
}

async function load() {
  controller?.abort()
  const current = new AbortController()
  controller = current
  loading.value = true
  error.value = ''
  try {
    const response = await api<BenchmarksResponse>('/api/v1/eval/benchmarks', { all: 'true' }, current.signal)
    if (current.signal.aborted) return
    items.value = [
      ...(response.text ?? []).map((entry) => normalize(entry, 'llm')),
      ...(response.multimodal ?? []).map((entry) => normalize(entry, 'vlm')),
      ...(response.agent ?? []).map((entry) => normalize(entry, 'agent')),
      ...(response.aigc ?? []).map((entry) => normalize(entry, 'aigc')),
    ]
  } catch (e) {
    if (!current.signal.aborted) error.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (!current.signal.aborted) loading.value = false
  }
}

const countFor = (category: Category) => items.value.filter((item) => item.category === category).length
const tabLabel = (key: TabKey, label: string) =>
  key === 'all' ? `${label} (${items.value.length})` : `${label} (${countFor(key)})`

const allTags = computed(() => Array.from(new Set(items.value.flatMap((item) => item.tags))).sort())

const filtered = computed(() => {
  let result = tab.value === 'all' ? items.value : items.value.filter((item) => item.category === tab.value)
  if (selectedTags.value.length > 0)
    result = result.filter((item) => selectedTags.value.some((tag) => item.tags.includes(tag)))
  const q = debounced.value.toLowerCase().trim()
  if (q) {
    result = result.filter(
      (item) =>
        item.name.toLowerCase().includes(q) ||
        item.pretty_name.toLowerCase().includes(q) ||
        item.fullDescription.toLowerCase().includes(q) ||
        item.tags.some((tag) => tag.toLowerCase().includes(q)),
    )
  }
  return result
})

const pageCount = computed(() => Math.max(1, Math.ceil(filtered.value.length / PAGE_SIZE)))
const safePage = computed(() => Math.min(page.value, pageCount.value))
const paged = computed(() => filtered.value.slice((safePage.value - 1) * PAGE_SIZE, safePage.value * PAGE_SIZE))

// The markdown container lives inside the modal, which Naive UI mounts lazily:
// on the first open its DOM does not exist yet (and only appears after the
// enter transition starts), on later opens it is kept and merely hidden. A
// template ref read right after `show` turns true is therefore null the first
// time, which used to be papered over by polling and made the first open stall.
// A function ref solves it: Vue invokes it as soon as the element is mounted.
let vditorHost: HTMLElement | null = null
function bindVditorHost(el: Element | ComponentPublicInstance | null) {
  vditorHost = el instanceof HTMLElement ? el : null
  if (vditorHost && detail.value) void renderInto(vditorHost, detail.value)
}
function renderInto(el: HTMLElement, item: BenchmarkItem) {
  // Demote every heading two levels (h2 -> h4 ...): benchmark descriptions open
  // with section-level H2s that would otherwise rival the modal title.
  const demoted = item.fullDescription.replace(/^(#{1,4}) /gm, '##$1 ')
  return renderMarkdown(el, demoted, { cdn: '/vditor', theme: dark.value ? 'dark' : 'light' })
}
function renderDetail() {
  // Runs when the modal opens or the theme changes; on first open the host is
  // usually not mounted yet, in which case bindVditorHost renders instead.
  if (vditorHost && detail.value) void renderInto(vditorHost, detail.value)
}
// Importing the renderer warms vditor's engine (Lute, highlight.js, KaTeX) as
// soon as this page's code loads, so the first detail modal does not stall.
watch(detailBool, (shown) => {
  if (shown) void renderDetail()
})
watch(dark, () => {
  if (detailBool.value) void renderDetail()
})

function overviewOf(item: BenchmarkItem): string {
  const first = item.fullDescription.split('\n## ').find(Boolean) ?? item.fullDescription
  return stripMarkdown(first.startsWith('## ') ? first.slice(3) : first)
}
function descriptionPreview(item: BenchmarkItem): string {
  const overview = overviewOf(item)
  return overview.length > 260 ? `${overview.slice(0, 260)}…` : overview
}

function toggleTag(tag: string) {
  page.value = 1
  selectedTags.value = selectedTags.value.includes(tag)
    ? selectedTags.value.filter((t) => t !== tag)
    : [...selectedTags.value, tag]
}

watch(search, (value) => {
  clearTimeout(timer)
  timer = setTimeout(() => {
    debounced.value = value
    page.value = 1
  }, 300)
})
watch(tab, () => {
  page.value = 1
})
onBeforeUnmount(() => {
  controller?.abort()
  clearTimeout(timer)
})
void load()
</script>
<template>
  <n-flex vertical :size="20">
    <div class="page-heading">
      <div>
        <h1>Benchmarks</h1>
        <p class="muted">Browse available benchmarks: filter by category, tag or keyword, and click a card for details.</p>
      </div>
    </div>
    <n-alert v-if="error" type="error" title="无法加载基准目录">{{ error }} <n-button size="small" @click="load">重试</n-button></n-alert>
    <n-card :bordered="false">
      <n-flex vertical :size="16">
        <n-flex align="center" :size="12" :wrap="true">
          <n-flex align="center" :size="4" :wrap="true">
            <n-button v-for="item in TABS" :key="item.key" size="small"
              :quaternary="tab !== item.key" :secondary="tab === item.key"
              :type="tab === item.key ? 'info' : 'default'" @click="tab = item.key">{{ tabLabel(item.key, item.label) }}</n-button>
          </n-flex>
          <n-input v-model:value="search" clearable placeholder="Search name, description or tags…" class="search-input" />
        </n-flex>
        <!-- The hint is static and always shown; only the tag list depends on the catalogue. -->
        <n-flex vertical :size="4" :wrap="false">
          <n-flex align="center" :size="4" :wrap="false" class="filter-hint">
            <n-icon :component="Pricetags" :size="14" />
            <span>Filter by tag</span>
          </n-flex>
          <n-flex v-if="loading" align="center" :size="6" :wrap="true">
            <!-- Rectangular placeholders sized like the small checkable tags. -->
            <n-skeleton v-for="n in TAG_SKELETONS" :key="n" :width="56 + ((n * 23) % 50)" :height="24" :border-radius="12" :sharp="false" />
          </n-flex>
          <n-flex v-else align="center" :size="6" :wrap="true">
            <n-tag v-for="tag in allTags" :key="tag" checkable round size="small" :checked="selectedTags.includes(tag)"
              @update:checked="() => toggleTag(tag)">{{ tag }}</n-tag>
          </n-flex>
        </n-flex>
      </n-flex>
    </n-card>
    <n-grid v-if="loading" cols="1 s:2 l:3 xl:4" responsive="screen" :x-gap="16" :y-gap="16">
      <n-gi v-for="n in SKELETON_CARDS" :key="n">
        <n-card size="small" class="bench-card">
          <template #header>
            <n-flex align="center" justify="space-between" :size="8">
              <n-skeleton text style="width: 55%" />
              <n-skeleton :width="38" :height="16" :border-radius="3" />
            </n-flex>
          </template>
          <n-flex vertical :size="10">
            <n-skeleton text :repeat="3" />
          </n-flex>
          <template #footer>
            <n-flex align="center" justify="space-between" :size="8">
              <n-skeleton text style="width: 30%" />
              <n-skeleton text style="width: 25%" />
            </n-flex>
          </template>
        </n-card>
      </n-gi>
    </n-grid>
    <div v-else>
      <n-empty v-if="!paged.length" description="没有匹配的基准。" class="empty-state" />
      <n-grid v-else cols="1 s:2 l:3 xl:4" responsive="screen" :x-gap="16" :y-gap="16">
        <n-gi v-for="item in paged" :key="item.name">
          <n-card size="small" hoverable class="bench-card" @click="detail = item">
            <template #header>
              <n-flex vertical :size="2">
                <span class="bench-title">{{ item.pretty_name }}</span>
                <span class="muted mono bench-card-name">{{ item.name }}</span>
              </n-flex>
            </template>
            <template #header-extra>
              <n-tag size="tiny" :type="CATEGORY_BADGE[item.category].type" :bordered="false">{{ CATEGORY_BADGE[item.category].label }}</n-tag>
            </template>
            <p class="bench-preview">{{ descriptionPreview(item) }}</p>
            <template #footer>
              <n-flex align="center" justify="space-between" :size="8">
                <n-flex align="center" :size="4">
                  <n-tag v-for="tag in item.tags.slice(0, 3)" :key="tag" size="tiny" round :bordered="false">{{ tag }}</n-tag>
                  <span v-if="item.tags.length > 3" class="muted">+{{ item.tags.length - 3 }}</span>
                </n-flex>
                <span class="muted">{{ item.subset_list.length ? `${item.subset_list.length} subsets · ` : '' }}{{ format(item.total_samples, 0) }} samples</span>
              </n-flex>
            </template>
          </n-card>
        </n-gi>
      </n-grid>
    </div>
    <n-flex v-if="pageCount > 1" justify="center">
      <n-pagination v-model:page="page" :page-count="pageCount" />
    </n-flex>
    <n-modal v-model:show="detailBool" preset="card" :style="{ width: '860px', maxWidth: '94vw' }">
      <template #header>
        <!-- v-if guards the slot against detail=null during close: the tag row
             reads detail.category and must not render on the null pass. -->
        <n-flex v-if="detail" vertical :size="2">
          <n-flex align="center" :size="20" :wrap="false" class="modal-title-row">
            <span class="modal-title">{{ detail?.pretty_name }}</span>
            <n-tag size="small" :type="CATEGORY_BADGE[detail.category].type" :bordered="false">{{ CATEGORY_BADGE[detail.category].label }}</n-tag>
          </n-flex>
          <span class="bench-name">{{ detail?.name }}</span>
        </n-flex>
      </template>
      <n-flex v-if="detail" vertical :size="4">
        <n-flex align="center" :size="48" :wrap="true">
          <n-statistic label="Samples" :value="format(detail.total_samples, 0)" />
          <n-statistic label="Subsets" :value="detail.subset_list.length" />
          <n-statistic label="Few-shot" :value="detail.few_shot_num" />
          <n-button v-if="detail.paper_url" quaternary type="info" size="small" tag="a" :href="detail.paper_url" target="_blank">
            Paper ↗
          </n-button>
        </n-flex>
        <n-divider class="meta-divider" />
        <div :ref="bindVditorHost" class="vditor-body" />
      </n-flex>
    </n-modal>
  </n-flex>
</template>
<style scoped>
h1 { margin: 8px 0; font-size: 30px; letter-spacing: -.7px; line-height: 1.3; }
p { margin: 6px 0; }
.page-heading { display: flex; align-items: center; justify-content: space-between; gap: 20px; }
.filter-hint { color: var(--muted); font-size: 14px; }
.search-input { max-width: 340px; margin-left: auto; min-width: 200px; flex: 1; }
.bench-card { cursor: pointer; min-width: 0; height: 100%; }
.bench-title { font-weight: 600; overflow-wrap: anywhere; }
.bench-card-name { font-size: 12px; }
.bench-preview { margin: 0; color: var(--muted); font-size: 13px; line-height: 1.55; min-height: 60px; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.mono { font-family: v-mono, ui-monospace, Consolas, monospace; font-size: 12px; }
.modal-title { font-size: 28px; font-weight: 700; letter-spacing: -.3px; flex: 0 1 auto; min-width: 0; overflow-wrap: anywhere; }
.modal-title-row { min-width: 0; flex: 1 1 auto; }
.bench-name { font-family: v-mono, ui-monospace, Consolas, monospace; font-size: 18px; color: var(--muted); }
.empty-state { padding: 60px 0; }
.vditor-body :deep(.vditor-reset) { font-size: 14px; padding: 0; }
.vditor-body :deep(.vditor-reset > :first-child) { margin-top: 0; }
.meta-divider { margin: 0; }
</style>
