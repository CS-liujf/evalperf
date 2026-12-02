<script lang="ts" setup>
import { computed, ref } from 'vue'
import { NButton, NDataTable } from 'naive-ui'
import type { DataTableInst } from 'naive-ui'
import { format } from '../api/client'
const props = withDefaults(defineProps<{ columns: string[]; rows: Record<string, unknown>[]; loading?: boolean; name?: string; exportable?: boolean }>(), { name: 'table', exportable: true })
const table = ref<DataTableInst | null>(null)
const COLUMN_WIDTH = 110
// Columns whose values are wider than a bare number, e.g. "16320 (99.6%)".
const WIDE_COLUMNS: Record<string, number> = { 'Cache hit': 140 }
const widthOf = (key: string) => WIDE_COLUMNS[key] ?? COLUMN_WIDTH
const tableColumns = computed(() => props.columns.map(key => ({ key, title: key, minWidth: widthOf(key), ellipsis: { tooltip: true }, render: (row: Record<string, unknown>) => format(row[key], 3) })))
// Sum of the column widths, so wider columns are not squeezed by the scroll area.
const tableWidth = computed(() => Math.max(500, props.columns.reduce((sum, key) => sum + widthOf(key) + 5, 0)))
function exportCsv() {
  table.value?.downloadCsv({ fileName: props.name })
}
defineExpose({ exportCsv })
</script>
<template>
  <div class="grid-wrap">
    <div class="grid-toolbar"><n-button v-if="exportable" size="tiny" quaternary type="info" @click="exportCsv">Download CSV</n-button></div>
    <n-data-table ref="table" :columns="tableColumns" :data="rows" :loading="loading" :bordered="false" :single-line="false" :scroll-x="tableWidth" size="small" :pagination="rows.length > 15 ? { pageSize: 15 } : false" />
  </div>
</template>
<style scoped>
.grid-wrap { min-width: 0; }
.grid-toolbar { display: flex; justify-content: flex-end; margin-bottom: 6px; }
</style>
