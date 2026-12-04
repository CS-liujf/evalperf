import { api } from '../../api/client'
import type {
  DeleteReportResponse,
  ListReportsResponse,
  LoadReportResponse,
  ReportSummary,
} from '../../api/generated/contracts'

/** A report is addressed by (run_id, model_id); the list API echoes both on every row. */
export interface ReportRef {
  runId: string
  modelId: string
}
export const refKey = (ref: ReportRef) => `${ref.runId}\u0000${ref.modelId}`
export function parseRefKey(key: string): ReportRef {
  const [runId = '', modelId = ''] = key.split('\u0000')
  return { runId, modelId }
}
/** The list API echoes run_id / model_id on every row (snake_case). */
export const toRef = (row: ReportSummary): ReportRef => ({ runId: row.run_id, modelId: row.model_id })
export const rowKey = (row: ReportSummary) => refKey(toRef(row))
export function reportPath(ref: ReportRef) {
  return `/api/v1/reports/runs/${encodeURIComponent(ref.runId)}/models/${encodeURIComponent(ref.modelId)}`
}
export interface ListParams {
  rootPath: string
  search?: string
  models?: string[]
  datasets?: string[]
  sortBy?: 'model' | 'dataset' | 'time'
  sortOrder?: 'asc' | 'desc'
  groupByModel?: boolean
  page?: number
  pageSize?: number
}
export function listReports(params: ListParams, signal?: AbortSignal) {
  return api<ListReportsResponse>(
    '/api/v1/reports',
    {
      root_path: params.rootPath,
      search: params.search || undefined,
      models: params.models?.length ? params.models!.join(';') : undefined,
      datasets: params.datasets?.length ? params.datasets!.join(';') : undefined,
      sort_by: params.sortBy,
      sort_order: params.sortOrder,
      group_by: params.groupByModel ? 'model' : undefined,
      page: params.page,
      page_size: params.pageSize,
    },
    signal,
  )
}
export function deleteReport(rootPath: string, ref: ReportRef) {
  // DELETE carries root_path as a query parameter, like the original client.
  return fetch(`${reportPath(ref)}?root_path=${encodeURIComponent(rootPath)}`, { method: 'DELETE' }).then(
    async (response) => {
      const body = await response.json().catch(() => ({ error: `HTTP ${response.status}` }))
      if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`)
      return body as DeleteReportResponse
    },
  )
}
export function loadReport(rootPath: string, ref: ReportRef, signal?: AbortSignal) {
  return api<LoadReportResponse>(`${reportPath(ref)}`, { root_path: rootPath }, signal)
}
