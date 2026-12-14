<script lang="ts" setup>
import { ArrowUpOutline, CloseOutline, ListOutline } from '@vicons/ionicons-v5'
import { NIcon } from 'naive-ui'
import { type CSSProperties, computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { dark } from '../state'

export interface TocSubItem {
  id: string
  label: string
  /** Optional callback to open a collapsed panel before scrolling to this item. */
  ensureExpanded?: () => void
}

export interface TocSection {
  id: string
  label: string
  badge?: string
  children?: TocSubItem[]
}

const props = defineProps<{
  sections: TocSection[]
  /** CSS selector of the scroll container hosting the anchored elements. */
  scrollContainer?: string
}>()

const STORAGE_KEY = 'veval.floatingToc.pos'
const FAB_SIZE = 48
const PANEL_WIDTH = 272
const PANEL_MAX_HEIGHT = 480
const EDGE_MARGIN = 14
const TOP_SAFE = 76 // 64px fixed header + 12px breathing room
const DRAG_THRESHOLD = 5

const open = ref(false)
const activeId = ref<string>('')
const pos = ref<{ x: number; y: number }>({ x: 0, y: 0 })
const panelPos = ref<{ x: number; y: number }>({ x: 0, y: 0 })
const panelOpenUp = ref(false)
const panelOpenLeft = ref(true)
const positioned = ref(false)
const dragging = ref(false)

let dragPointerId: number | null = null
let dragStartPointer = { x: 0, y: 0 }
let dragStartPos = { x: 0, y: 0 }
let dragMoved = false
let scrollEl: HTMLElement | null = null
let scrollRaf = 0

function clampFabPos(x: number, y: number): { x: number; y: number } {
  const maxX = Math.max(EDGE_MARGIN, window.innerWidth - FAB_SIZE - EDGE_MARGIN)
  const maxY = Math.max(TOP_SAFE, window.innerHeight - FAB_SIZE - EDGE_MARGIN)
  return {
    x: Math.round(Math.min(maxX, Math.max(EDGE_MARGIN, x))),
    y: Math.round(Math.min(maxY, Math.max(TOP_SAFE, y))),
  }
}

function defaultPos(): { x: number; y: number } {
  return clampFabPos(window.innerWidth - FAB_SIZE - 28, window.innerHeight - FAB_SIZE - 36)
}

function loadSavedPos(): { x: number; y: number } {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) {
      const parsed = JSON.parse(raw) as { x?: unknown; y?: unknown }
      if (typeof parsed.x === 'number' && typeof parsed.y === 'number') {
        return clampFabPos(parsed.x, parsed.y)
      }
    }
  } catch {
    // ignore storage errors
  }
  return defaultPos()
}

function savePos(next: { x: number; y: number }): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next))
  } catch {
    // ignore storage errors
  }
}

function clampPanelPos(x: number, y: number, openUp: boolean): { x: number; y: number } {
  const vw = window.innerWidth
  const vh = window.innerHeight
  const maxX = Math.max(EDGE_MARGIN, vw - PANEL_WIDTH - EDGE_MARGIN)
  const clampedX = Math.round(Math.min(maxX, Math.max(EDGE_MARGIN, x)))
  if (openUp) {
    // y stores distance from viewport bottom when anchored upward.
    const maxBottom = Math.max(EDGE_MARGIN, vh - TOP_SAFE - 160)
    return { x: clampedX, y: Math.round(Math.min(maxBottom, Math.max(EDGE_MARGIN, y))) }
  }
  const maxY = Math.max(TOP_SAFE, vh - 180)
  return { x: clampedX, y: Math.round(Math.min(maxY, Math.max(TOP_SAFE, y))) }
}

function openPanel(): void {
  const vw = window.innerWidth
  const vh = window.innerHeight
  const openLeft = pos.value.x + FAB_SIZE / 2 > vw / 2
  const openUp = pos.value.y + FAB_SIZE / 2 > vh / 2
  panelOpenLeft.value = openLeft
  panelOpenUp.value = openUp
  const rawX = openLeft ? pos.value.x + FAB_SIZE - PANEL_WIDTH : pos.value.x
  const rawY = openUp ? vh - (pos.value.y + FAB_SIZE) : pos.value.y
  panelPos.value = clampPanelPos(rawX, rawY, openUp)
  open.value = true
  updateActiveSection()
}

/** Position the expanded panel near the circle while keeping it strictly inside the viewport. */
const panelStyle = computed<CSSProperties>(() => {
  const vh = typeof window !== 'undefined' ? window.innerHeight : 800
  const maxH = Math.min(PANEL_MAX_HEIGHT, Math.max(220, vh - TOP_SAFE - EDGE_MARGIN))

  if (panelOpenUp.value) {
    const bottom = panelPos.value.y
    return {
      left: `${panelPos.value.x}px`,
      bottom: `${bottom}px`,
      width: `${PANEL_WIDTH}px`,
      maxHeight: `${Math.round(Math.min(maxH, vh - bottom - TOP_SAFE))}px`,
    }
  }
  const top = panelPos.value.y
  return {
    left: `${panelPos.value.x}px`,
    top: `${top}px`,
    width: `${PANEL_WIDTH}px`,
    maxHeight: `${Math.round(Math.min(maxH, vh - top - EDGE_MARGIN))}px`,
  }
})

const fabStyle = computed<Record<string, string>>(() => ({
  left: `${pos.value.x}px`,
  top: `${pos.value.y}px`,
}))

function startDrag(event: PointerEvent, mode: 'fab' | 'panel'): void {
  if (event.button !== 0) return
  const target = event.currentTarget as HTMLElement | null
  if (!target) return
  dragPointerId = event.pointerId
  dragStartPointer = { x: event.clientX, y: event.clientY }
  dragStartPos = mode === 'fab' ? { ...pos.value } : { ...panelPos.value }
  dragMoved = false
  dragging.value = true
  target.setPointerCapture(event.pointerId)

  const onMove = (ev: PointerEvent) => {
    if (ev.pointerId !== dragPointerId) return
    const dx = ev.clientX - dragStartPointer.x
    const dy = ev.clientY - dragStartPointer.y
    if (!dragMoved && Math.hypot(dx, dy) >= DRAG_THRESHOLD) {
      dragMoved = true
    }
    if (!dragMoved) return
    if (mode === 'fab') {
      pos.value = clampFabPos(dragStartPos.x + dx, dragStartPos.y + dy)
    } else {
      const nextY = panelOpenUp.value ? dragStartPos.y - dy : dragStartPos.y + dy
      panelPos.value = clampPanelPos(dragStartPos.x + dx, nextY, panelOpenUp.value)
    }
  }

  const finish = (ev: PointerEvent) => {
    if (ev.pointerId !== dragPointerId) return
    dragPointerId = null
    dragging.value = false
    target.removeEventListener('pointermove', onMove)
    target.removeEventListener('pointerup', finish)
    target.removeEventListener('pointercancel', finish)
    if (target.hasPointerCapture(ev.pointerId)) {
      target.releasePointerCapture(ev.pointerId)
    }
    if (dragMoved) {
      if (mode === 'panel') {
        const fabX = panelOpenLeft.value ? panelPos.value.x + PANEL_WIDTH - FAB_SIZE : panelPos.value.x
        const fabY = panelOpenUp.value ? window.innerHeight - panelPos.value.y - FAB_SIZE : panelPos.value.y
        pos.value = clampFabPos(fabX, fabY)
      }
      savePos(pos.value)
    } else if (mode === 'fab') {
      openPanel()
    }
  }

  target.addEventListener('pointermove', onMove)
  target.addEventListener('pointerup', finish)
  target.addEventListener('pointercancel', finish)
}

function handleResize(): void {
  pos.value = clampFabPos(pos.value.x, pos.value.y)
  if (open.value) {
    panelPos.value = clampPanelPos(panelPos.value.x, panelPos.value.y, panelOpenUp.value)
  }
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && open.value) {
    open.value = false
  }
}

const allIds = computed<string[]>(() => {
  const ids: string[] = []
  for (const section of props.sections) {
    ids.push(section.id)
    for (const child of section.children ?? []) {
      ids.push(child.id)
    }
  }
  return ids
})

function updateActiveSection(): void {
  const ids = allIds.value
  if (!ids.length) {
    activeId.value = ''
    return
  }
  const containerTop = scrollEl ? scrollEl.getBoundingClientRect().top : TOP_SAFE
  const threshold = containerTop + 96
  let current = ids[0]
  for (const id of ids) {
    const el = document.getElementById(id)
    if (!el) continue
    if (el.getBoundingClientRect().top <= threshold) {
      current = id
    }
  }
  activeId.value = current
}

function onScroll(): void {
  if (scrollRaf) return
  scrollRaf = requestAnimationFrame(() => {
    scrollRaf = 0
    updateActiveSection()
  })
}

function scrollToId(id: string, ensureExpanded?: () => void): void {
  ensureExpanded?.()
  activeId.value = id
  void nextTick().then(() => {
    requestAnimationFrame(() => {
      const el = document.getElementById(id)
      if (!el) return
      el.scrollIntoView({ behavior: 'smooth', block: 'start' })
    })
  })
}

function scrollToTop(): void {
  if (scrollEl) {
    scrollEl.scrollTo({ top: 0, behavior: 'smooth' })
  } else {
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }
}

watch(
  () => props.sections,
  () => {
    void nextTick().then(updateActiveSection)
  },
)

onMounted(() => {
  pos.value = loadSavedPos()
  positioned.value = true
  scrollEl = document.querySelector<HTMLElement>(props.scrollContainer || '.app-body')
  ;(scrollEl ?? window).addEventListener('scroll', onScroll, { passive: true })
  window.addEventListener('resize', handleResize)
  window.addEventListener('keydown', handleKeydown)
  void nextTick().then(updateActiveSection)
})

onBeforeUnmount(() => {
  if (scrollRaf) cancelAnimationFrame(scrollRaf)
  ;(scrollEl ?? window).removeEventListener('scroll', onScroll)
  window.removeEventListener('resize', handleResize)
  window.removeEventListener('keydown', handleKeydown)
})
</script>

<template>
  <teleport to="body">
    <div v-if="positioned && sections.length" class="floating-toc-root" :class="{ dark }">
      <button
        v-if="!open"
        type="button"
        class="toc-fab"
        :class="{ 'is-dragging': dragging }"
        :style="fabStyle"
        title="Contents (drag to move, click to open)"
        aria-label="Open page contents"
        @pointerdown="startDrag($event, 'fab')"
      >
        <n-icon :size="22" :component="ListOutline" />
      </button>

      <aside
        v-else
        class="toc-panel"
        :class="{ 'is-dragging': dragging }"
        :style="panelStyle"
        aria-label="Page contents"
      >
        <div
          class="toc-header"
          title="Drag to reposition"
          @pointerdown="startDrag($event, 'panel')"
        >
          <span class="toc-title">
            <n-icon :size="15" :component="ListOutline" />
            <span>Contents</span>
          </span>
          <div class="toc-header-actions" @pointerdown.stop>
            <button
              type="button"
              class="toc-icon-btn"
              title="Back to top"
              aria-label="Back to top"
              @click="scrollToTop"
            >
              <n-icon :size="15" :component="ArrowUpOutline" />
            </button>
            <button
              type="button"
              class="toc-icon-btn"
              title="Collapse (Esc)"
              aria-label="Collapse contents"
              @click="open = false"
            >
              <n-icon :size="16" :component="CloseOutline" />
            </button>
          </div>
        </div>

        <nav class="toc-body">
          <div v-for="section in sections" :key="section.id" class="toc-group">
            <button
              type="button"
              class="toc-item toc-section"
              :class="{ 'is-active': activeId === section.id }"
              @click="scrollToId(section.id)"
            >
              <span class="toc-label">{{ section.label }}</span>
              <span v-if="section.badge" class="toc-badge">{{ section.badge }}</span>
            </button>
            <div v-if="section.children?.length" class="toc-children">
              <button
                v-for="child in section.children"
                :key="child.id"
                type="button"
                class="toc-item toc-child"
                :class="{ 'is-active': activeId === child.id }"
                @click="scrollToId(child.id, child.ensureExpanded)"
              >
                <span class="toc-label">{{ child.label }}</span>
              </button>
            </div>
          </div>
        </nav>
      </aside>
    </div>
  </teleport>
</template>

<style scoped>
.floating-toc-root {
  --toc-bg: rgba(255, 255, 255, 0.94);
  --toc-border: rgba(15, 23, 42, 0.12);
  --toc-text: #202124;
  --toc-muted: #686e79;
  --toc-hover: rgba(14, 165, 233, 0.08);
  --toc-accent: #0284c7;
  --toc-accent-bg: rgba(14, 165, 233, 0.13);
  --toc-shadow: 0 10px 30px rgba(15, 23, 42, 0.16);
  --toc-fab-bg: #ffffff;
  --toc-fab-hover: #f8fafc;
  --toc-fab-color: #334155;
  --toc-fab-border: rgba(15, 23, 42, 0.1);
  --toc-fab-shadow: 0 4px 16px rgba(15, 23, 42, 0.12), 0 1px 4px rgba(15, 23, 42, 0.08);
  --toc-fab-hover-shadow: 0 6px 22px rgba(15, 23, 42, 0.16), 0 2px 6px rgba(15, 23, 42, 0.1);
  --toc-guide: rgba(15, 23, 42, 0.12);
  --toc-badge-bg: rgba(15, 23, 42, 0.06);
}

.floating-toc-root.dark {
  --toc-bg: rgba(28, 28, 34, 0.94);
  --toc-border: rgba(255, 255, 255, 0.12);
  --toc-text: #eeeeef;
  --toc-muted: #a5a7af;
  --toc-hover: rgba(56, 189, 248, 0.1);
  --toc-accent: #38bdf8;
  --toc-accent-bg: rgba(56, 189, 248, 0.16);
  --toc-shadow: 0 12px 32px rgba(0, 0, 0, 0.45);
  --toc-fab-bg: #26262c;
  --toc-fab-hover: #303038;
  --toc-fab-color: #e2e8f0;
  --toc-fab-border: rgba(255, 255, 255, 0.14);
  --toc-fab-shadow: 0 6px 20px rgba(0, 0, 0, 0.45), 0 1px 4px rgba(0, 0, 0, 0.3);
  --toc-fab-hover-shadow: 0 8px 26px rgba(0, 0, 0, 0.55), 0 2px 6px rgba(0, 0, 0, 0.35);
  --toc-guide: rgba(255, 255, 255, 0.12);
  --toc-badge-bg: rgba(255, 255, 255, 0.09);
}

.toc-fab {
  position: fixed;
  z-index: 1200;
  width: 48px;
  height: 48px;
  border-radius: 50%;
  border: 1px solid var(--toc-fab-border);
  background: var(--toc-fab-bg);
  color: var(--toc-fab-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: grab;
  user-select: none;
  touch-action: none;
  box-shadow: var(--toc-fab-shadow);
  transition: transform 0.15s ease, background-color 0.15s ease, box-shadow 0.15s ease;
}

.toc-fab:hover {
  background: var(--toc-fab-hover);
  box-shadow: var(--toc-fab-hover-shadow);
  transform: scale(1.06);
}

.toc-fab.is-dragging {
  cursor: grabbing;
  transform: scale(1.04);
  transition: none;
}

.toc-panel {
  position: fixed;
  z-index: 1200;
  display: flex;
  flex-direction: column;
  background: var(--toc-bg);
  color: var(--toc-text);
  border: 1px solid var(--toc-border);
  border-radius: 12px;
  box-shadow: var(--toc-shadow);
  backdrop-filter: blur(12px);
  overflow: hidden;
  font-family: v-sans, Inter, -apple-system, 'Segoe UI', sans-serif;
}

.toc-panel.is-dragging {
  user-select: none;
}

.toc-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 10px 10px 14px;
  border-bottom: 1px solid var(--toc-border);
  cursor: grab;
  user-select: none;
  touch-action: none;
  flex-shrink: 0;
}

.toc-panel.is-dragging .toc-header {
  cursor: grabbing;
}

.toc-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.1px;
}

.toc-header-actions {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.toc-icon-btn {
  width: 26px;
  height: 26px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--toc-muted);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background-color 0.12s ease, color 0.12s ease;
}

.toc-icon-btn:hover {
  background: var(--toc-hover);
  color: var(--toc-text);
}

.toc-body {
  padding: 8px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
  scrollbar-width: var(--n-scrollbar-size);
  scrollbar-color: var(--n-scrollbar-color) transparent;
}

.toc-body::-webkit-scrollbar {
  width: var(--n-scrollbar-size);
  height: var(--n-scrollbar-size-y);
}

.toc-body::-webkit-scrollbar-track,
.toc-body::-webkit-scrollbar-corner {
  background: transparent;
}

.toc-body::-webkit-scrollbar-thumb {
  background-color: var(--n-scrollbar-color);
  border-radius: var(--n-scrollbar-radius);
  border: 2px solid transparent;
  background-clip: padding-box;
  transition: background-color 0.2s cubic-bezier(0.4, 0, 0.2, 1);
}

.toc-body::-webkit-scrollbar-thumb:hover {
  background-color: var(--n-scrollbar-color-hover);
}

.toc-body::-webkit-scrollbar-button,
.toc-body::-webkit-scrollbar-button:single-button {
  display: none;
  width: 0;
  height: 0;
}

.toc-group {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.toc-item {
  width: 100%;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--toc-text);
  text-align: left;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  transition: background-color 0.12s ease, color 0.12s ease;
}

.toc-section {
  padding: 6px 10px;
  font-size: 13px;
  font-weight: 600;
}

.toc-children {
  display: flex;
  flex-direction: column;
  gap: 1px;
  margin-left: 14px;
  padding-left: 8px;
  border-left: 1px solid var(--toc-guide);
}

.toc-child {
  padding: 5px 8px;
  font-size: 12px;
  font-weight: 400;
  color: var(--toc-muted);
}

.toc-item:hover {
  background: var(--toc-hover);
  color: var(--toc-text);
}

.toc-item.is-active {
  background: var(--toc-accent-bg);
  color: var(--toc-accent);
  font-weight: 600;
}

.toc-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.toc-badge {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 500;
  color: var(--toc-muted);
  background: var(--toc-badge-bg);
  padding: 1px 6px;
  border-radius: 999px;
}

.toc-item.is-active .toc-badge {
  color: var(--toc-accent);
}
</style>
