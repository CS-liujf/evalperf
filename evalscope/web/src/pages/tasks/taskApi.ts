import { api } from '../../api/client'
import type {
  ActiveTaskInfo,
  EvalInvokeResponse,
  ListActiveTasksResponse,
  LogResponse,
  TaskStatusResponse,
} from '../../api/generated/contracts'

export type TaskScope = 'eval' | 'perf'
export class TaskHttpError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message)
  }
}
export async function postTask<T>(
  path: string,
  payload: Record<string, unknown>,
  taskId: string,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'EvalScope-Task-Id': taskId },
    body: JSON.stringify(payload),
    signal,
  })
  const data = await response.json().catch(() => ({ error: `HTTP ${response.status}` }))
  if (!response.ok) throw new TaskHttpError(data.error || `HTTP ${response.status}`, response.status)
  return data as T
}
export const activeTasks = (signal?: AbortSignal) => api<ListActiveTasksResponse>('/api/v1/tasks/active', {}, signal)
export const getTask = (id: string, signal?: AbortSignal) =>
  api<ActiveTaskInfo>(`/api/v1/tasks/${encodeURIComponent(id)}`, {}, signal)
export const getLog = (kind: TaskScope, id: string, signal?: AbortSignal) =>
  api<LogResponse>(`/api/v1/${kind}/log`, { task_id: id, page: 500 }, signal)
export const submitTask = (kind: TaskScope, id: string, payload: Record<string, unknown>, signal?: AbortSignal) =>
  postTask<EvalInvokeResponse>(`/api/v1/${kind}/invoke`, payload, id, signal)
export const stopTask = (kind: TaskScope, id: string) =>
  postTask<TaskStatusResponse>(`/api/v1/${kind}/stop?task_id=${encodeURIComponent(id)}`, {}, id)
