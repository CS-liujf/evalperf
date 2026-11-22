<script lang="ts" setup>
import { computed, ref } from 'vue'
import { NButton, NDataTable } from 'naive-ui'
import type { DataTableInst } from 'naive-ui'
import { format } from '../api/client'
const props = withDefaults(defineProps<{ columns: string[]; rows: Record<string, unknown>[]; loading?: boolean; name?: string; exportable?: boolean }>(), { name: 'table', exportable: true })
const table = ref<DataTableInst | null>(null)
const tableColumns = computed(() => props.columns.map(key => ({ key, title: key, minWidth: 110, ellipsis: { tooltip: true }, render: (row: Record<string, unknown>) => format(row[key], 3) })))
function exportCsv() {
  table.value?.downloadCsv({ fileName: props.name })
}
defineExpose({ exportCsv })
</script>
<template>
  <div class="grid-wrap">
    <div class="grid-toolbar"><n-button v-if="exportable" size="tiny" quaternary type="info" @click="exportCsv">Download CSV</n-button></div>
    <n-data-table ref="table" :columns="tableColumns" :data="rows" :loading="loading" :bordered="false" :single-line="false" :scroll-x="Math.max(500, columns.length * 115)" size="small" :pagination="rows.length > 15 ? { pageSize: 15 } : false" />
  </div>
</template>
<style scoped>
.grid-wrap { min-width: 0; }
.grid-toolbar { display: flex; justify-content: flex-end; margin-bottom: 6px; }
</style>
