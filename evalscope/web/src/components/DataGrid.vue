<script lang="ts" setup>
import type { DataTableColumns, DataTableInst } from 'naive-ui'
import { NButton, NDataTable } from 'naive-ui'
import type { VNodeChild } from 'vue'
import { computed, ref } from 'vue'
import { format } from '../api/client'

type Row = Record<string, unknown>
const props = withDefaults(
  defineProps<{
    columns: string[]
    rows: Row[]
    loading?: boolean
    name?: string
    exportable?: boolean
    paged?: boolean
    expand?: (row: Row) => VNodeChild
    rowKey?: string
  }>(),
  { name: 'table', exportable: true, paged: true },
)
const table = ref<DataTableInst | null>(null)
const COLUMN_WIDTH = 110
// Columns whose values are wider than a bare number, e.g. "16320 (99.6%)".
const WIDE_COLUMNS: Record<string, number> = { 'Cache hit': 140 }
const widthOf = (key: string) => WIDE_COLUMNS[key] ?? COLUMN_WIDTH
const tableColumns = computed<DataTableColumns<Row>>(() => [
  // With an `expand` function every row gets an expand arrow; what it returns is shown under the row.
  ...(props.expand ? [{ type: 'expand' as const, renderExpand: (row: Row) => props.expand!(row) }] : []),
  ...props.columns.map((key) => ({
    key,
    title: key,
    minWidth: widthOf(key),
    ellipsis: { tooltip: true },
    render: (row: Row) => format(row[key], 3),
  })),
])
// Rows are told apart by this field, e.g. to remember which ones are expanded.
const rowKeyFn = computed(() => (props.rowKey ? (row: Row) => String(row[props.rowKey!]) : undefined))
// Sum of the column widths, so wider columns are not squeezed by the scroll area.
const tableWidth = computed(() =>
  Math.max(
    500,
    props.columns.reduce((sum, key) => sum + widthOf(key) + 5, 0),
  ),
)
function exportCsv() {
  table.value?.downloadCsv({ fileName: props.name })
}
defineExpose({ exportCsv })
</script>
<template>
  <div class="grid-wrap">
    <div class="grid-toolbar"><n-button v-if="exportable" size="tiny" quaternary type="info" @click="exportCsv">Download CSV</n-button></div>
    <n-data-table ref="table" :columns="tableColumns" :row-key="rowKeyFn" :data="rows" :loading="loading" :bordered="false" :single-line="false" :scroll-x="tableWidth" size="small" :pagination="paged && rows.length > 15 ? { pageSize: 15 } : false" />
  </div>
</template>
<style scoped>
.grid-wrap { min-width: 0; }
.grid-toolbar { display: flex; justify-content: flex-end; margin-bottom: 6px; }
</style>
