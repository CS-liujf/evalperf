<script lang="ts" setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { NAlert, NButton, NCard, NCollapse, NCollapseItem, NDescriptions, NDescriptionsItem, NEmpty, NFlex, NProgress, NTag, useDialog, useMessage } from 'naive-ui'
import type { ActiveTaskInfo, EvalInvokeResponse } from '../../api/generated/contracts'
import { getLog, getTask, stopTask, type TaskScope } from './taskApi'
const props = defineProps<{ taskId: string; kind: TaskScope; result?: EvalInvokeResponse; pending?: boolean }>()
const dialog = useDialog()
const message = useMessage()
const snapshot = ref<ActiveTaskInfo>()
const logs = ref('')
const error = ref('')
const logError = ref('')
const stopping = ref(false)
const stopped = ref(false)
const follow = ref(true)
const logElement = ref<HTMLElement>()
let timer: ReturnType<typeof setTimeout> | undefined
let controller: AbortController | undefined
let disposed = false
const terminalStates = ['completed','stopped','error']
const state = computed(() => stopped.value ? 'stopped' : snapshot.value?.status || (props.result?.status === 'error' ? 'error' : props.pending ? 'preparing' : props.result?.status || 'unknown'))
const terminal = computed(() => terminalStates.includes(state.value))
const statusType = computed(() => state.value === 'completed' ? 'success' : state.value === 'error' ? 'error' : state.value === 'stopped' ? 'warning' : 'info')
const percent = computed(() => state.value === 'completed' ? 100 : Math.max(0,Math.min(100,snapshot.value?.percent || 0)))
const configEntries = computed(() => Object.entries(snapshot.value?.config || {}).filter(([,v]) => v !== null && v !== undefined))
async function poll() {
  if (disposed || !props.taskId) return
  clearTimeout(timer)
  const current = new AbortController(); controller?.abort(); controller = current
  const id = props.taskId
  try { const task = await getTask(id,current.signal); if (!current.signal.aborted) { snapshot.value = task; error.value = '' } }
  catch(e) { if (!current.signal.aborted) error.value = e instanceof Error ? e.message : String(e) }
  try {
    const result = await getLog(props.kind,id,current.signal)
    if (!current.signal.aborted) {
      logs.value = result.text.replace(/\u001b\[[0-9;]*m/g,''); logError.value = ''
      if (follow.value) { await nextTick(); if (logElement.value) logElement.value.scrollTop = logElement.value.scrollHeight }
    }
  } catch(e) { if (!current.signal.aborted) logError.value = e instanceof Error ? e.message : String(e) }
  if (!disposed && !current.signal.aborted && !terminal.value) timer = setTimeout(() => { void poll() },2500)
}
function stop() {
  dialog.warning({title:'Stop task?',content:'Stop this task on the server? Partial results will remain in its output directory.',positiveText:'Stop task',negativeText:'Cancel',onPositiveClick:async () => {
    stopping.value = true
    try { await stopTask(props.kind,props.taskId); stopped.value = true; await poll() }
    catch(e) { message.error(e instanceof Error ? e.message : String(e)) }
    finally { stopping.value = false }
  }})
}
async function copyId() { try { await navigator.clipboard.writeText(props.taskId); message.success('Task ID copied') } catch { message.error('Copy failed') } }
watch(() => props.taskId, () => { snapshot.value = undefined; stopped.value = false; logs.value = ''; void poll() }, {immediate:true})
watch(() => props.result, () => { void poll() })
onBeforeUnmount(() => { disposed = true; clearTimeout(timer); controller?.abort() })
</script>
<template>
  <n-card title="Task monitor" :bordered="false">
    <template #header-extra><n-tag :bordered="false" :type="statusType">{{ state }}</n-tag></template>
    <n-flex vertical :size="16">
      <n-descriptions label-placement="left" :column="1" size="small">
        <n-descriptions-item label="Task ID"><n-button text @click="copyId">{{ taskId }}</n-button></n-descriptions-item>
        <n-descriptions-item label="Model">{{ snapshot?.alias || snapshot?.model || '—' }}</n-descriptions-item>
        <n-descriptions-item label="Endpoint">{{ snapshot?.endpoint || '—' }}</n-descriptions-item>
        <n-descriptions-item label="Started">{{ snapshot?.started_at?.replace('T',' ') || '—' }}</n-descriptions-item>
      </n-descriptions>
      <n-progress type="line" :percentage="percent" :status="state === 'error' ? 'error' : state === 'completed' ? 'success' : 'default'" />
      <n-alert v-if="error" type="warning" title="Task status unavailable">{{ error }}. Submission may still be running; retry status before launching another task.</n-alert>
      <n-alert v-if="result?.error" type="error">{{ result.error }}</n-alert>
      <n-flex :size="8"><n-button v-if="!terminal" type="error" secondary :loading="stopping" @click="stop">Stop task</n-button><n-button @click="poll">Refresh status</n-button><router-link v-if="snapshot?.report_url" :to="snapshot.report_url"><n-button type="info">View report</n-button></router-link></n-flex>
      <n-collapse><n-collapse-item title="Actual configuration" name="config"><n-descriptions label-placement="left" :column="1" size="small"><n-descriptions-item v-for="[key,value] in configEntries" :key="key" :label="key">{{ Array.isArray(value) ? value.join(', ') : value }}</n-descriptions-item></n-descriptions><n-empty v-if="!configEntries.length" description="Configuration is not available yet" /></n-collapse-item></n-collapse>
      <n-flex align="center" justify="space-between"><strong>Logs · last 500 lines</strong><n-button text type="info" @click="follow = !follow">{{ follow ? 'Auto-scroll on' : 'Auto-scroll off' }}</n-button></n-flex>
      <n-alert v-if="logError" type="warning">Logs are not available yet: {{ logError }}</n-alert>
      <pre ref="logElement" class="task-log">{{ logs || 'Waiting for task logs…' }}</pre>
      <pre v-if="result?.table" class="task-result">{{ result.table }}</pre>
    </n-flex>
  </n-card>
</template>
<style scoped>
.task-log { margin: 0; padding: 14px; background: #8881; border-radius: 6px; max-height: 460px; min-height: 180px; overflow: auto; font: 12px/1.6 v-mono, monospace; white-space: pre-wrap; overflow-wrap: anywhere; }
.task-result { margin: 0; padding: 12px; overflow: auto; font: 12px/1.6 v-mono, monospace; }
</style>
