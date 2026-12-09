import type { PerfConversationMessage, PerfInlineAccuracyMessage } from '../../api/generated/contracts'

export function fenced(lang: string, body: string): string {
  const longest = Math.max(2, ...(body.match(/`+/g) ?? []).map((m) => m.length))
  const fence = '`'.repeat(longest + 1)
  return `${fence}${lang}\n${body}\n${fence}`
}

type ToolCallLike = Record<string, unknown>

function formatToolCallsSections(toolCalls: ToolCallLike[]): string[] {
  const sections: string[] = []
  toolCalls.forEach((tc, idx) => {
    const fn = (tc.function as Record<string, unknown> | undefined) ?? {}
    const name = typeof fn.name === 'string' && fn.name ? fn.name : 'unknown'
    const label = toolCalls.length > 1 ? `Tool Call #${idx + 1}: \`${name}\`` : `Tool Call: \`${name}\``
    const rawArgs = fn.arguments
    let parsed: Record<string, unknown> | null = null
    if (typeof rawArgs === 'string') {
      try {
        const obj = JSON.parse(rawArgs)
        if (obj && typeof obj === 'object' && !Array.isArray(obj)) parsed = obj as Record<string, unknown>
      } catch {
        parsed = null
      }
    } else if (rawArgs && typeof rawArgs === 'object' && !Array.isArray(rawArgs)) {
      parsed = rawArgs as Record<string, unknown>
    }

    if (name.toLowerCase() === 'bash' && parsed) {
      const cmd =
        typeof parsed.command === 'string' ? parsed.command : typeof parsed.cmd === 'string' ? parsed.cmd : null
      if (cmd != null) {
        sections.push(`**${label}**\n\n${fenced('bash', cmd)}`)
        return
      }
    }
    const rendered = parsed ? JSON.stringify(parsed, null, 2) : String(rawArgs ?? '')
    sections.push(`**${label}**\n\n${fenced(parsed ? 'json' : 'text', rendered)}`)
  })
  return sections
}

export type AssistantPayloadLike = Pick<
  PerfInlineAccuracyMessage,
  'content' | 'reasoning_content' | 'tool_calls' | 'intent_codes'
>

export function formatAssistantMessageMarkdown(
  msg: AssistantPayloadLike | null | undefined,
  emptyText: string,
): string {
  if (!msg) return `*${emptyText}*`
  const sections: string[] = []

  if (msg.intent_codes?.length) {
    sections.push(`**Intent Codes:** ${msg.intent_codes.map((c) => `\`${c}\``).join(', ')}`)
  }
  if (msg.reasoning_content) {
    sections.push(`**Reasoning**\n\n${fenced('text', msg.reasoning_content)}`)
  }
  if (msg.content) {
    sections.push(`**Content**\n\n${fenced('text', msg.content)}`)
  }
  if (msg.tool_calls?.length) {
    sections.push(...formatToolCallsSections(msg.tool_calls))
  }

  return sections.length ? sections.join('\n\n') : `*${emptyText}*`
}

export function formatContextMessagesMarkdown(
  messages: PerfConversationMessage[] | null | undefined,
  emptyText: string,
): string {
  if (!messages?.length) return `*${emptyText}*`
  const blocks: string[] = []
  let toolIndex = 0
  const toolCount = messages.filter((m) => m.role === 'tool').length

  for (const msg of messages) {
    if (msg.role === 'user') {
      const body = msg.content ? fenced('text', msg.content) : '*Empty user message.*'
      blocks.push(`**User**\n\n${body}`)
      continue
    }
    if (msg.role === 'system') {
      const body = msg.content ? fenced('text', msg.content) : '*Empty system message.*'
      blocks.push(`**System**\n\n${body}`)
      continue
    }
    if (msg.role === 'tool') {
      toolIndex += 1
      const suffixParts: string[] = []
      if (msg.name) suffixParts.push(`\`${msg.name}\``)
      if (msg.tool_call_id) suffixParts.push(`\`${msg.tool_call_id}\``)
      const ordinal = toolCount > 1 ? ` #${toolIndex}` : ''
      const suffix = suffixParts.length ? ` (${suffixParts.join(' · ')})` : ''
      const body = msg.content ? fenced('text', msg.content) : '*Empty tool output.*'
      blocks.push(`**Tool Result${ordinal}**${suffix}\n\n${body}`)
      continue
    }
    if (msg.role === 'assistant') {
      const inner: string[] = []
      if (msg.reasoning_content) {
        inner.push(`*Reasoning*\n\n${fenced('text', msg.reasoning_content)}`)
      }
      if (msg.content) {
        inner.push(fenced('text', msg.content))
      }
      if (msg.tool_calls?.length) {
        inner.push(...formatToolCallsSections(msg.tool_calls))
      }
      blocks.push(`**Assistant (Previous)**\n\n${inner.length ? inner.join('\n\n') : '*Empty assistant message.*'}`)
    }
  }

  return blocks.length ? blocks.join('\n\n---\n\n') : `*${emptyText}*`
}
