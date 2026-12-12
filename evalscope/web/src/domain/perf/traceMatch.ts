import type { PerfTraceItem } from '../../api/generated/contracts'

export interface TraceIdentity {
  conversationId: string
  repeat: number
}

/**
 * Map each trace's ``trace_id`` to its ``(conversationId, repeat)`` pair.
 *
 * ``repeat`` is 1-based and increments in first-seen order whenever the same
 * ``conversation_id`` runs multiple times within one benchmark run, matching
 * ``inline_accuracy.json``'s ``(conversation_id, repeat)`` keying.
 */
export function buildTraceIdentityMap(traces: PerfTraceItem[]): Map<string, TraceIdentity> {
  const seen = new Map<string, number>()
  const out = new Map<string, TraceIdentity>()
  for (const trace of traces) {
    const convId = trace.conversation_id || trace.trace_id
    const repeat = (seen.get(convId) ?? 0) + 1
    seen.set(convId, repeat)
    out.set(trace.trace_id, { conversationId: convId, repeat })
  }
  return out
}

export function traceIdentityKey(conversationId: string, repeat?: number | null): string {
  return `${conversationId}::${repeat ?? 1}`
}
