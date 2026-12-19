/**
 * Per-turn score bar chart for the Inline Accuracy section of a perf report.
 */
import type { PerfInlineAccuracyTurn } from '../../api/generated/contracts'
import type { ChartSpec, TooltipDetail } from '../../charts/spec'

export type InlineScoreMode = 'semantic' | 'iou' | 'ai'

export interface InlineAccuracyChartTurn extends PerfInlineAccuracyTurn {
  ai_grade?: number | null
  ai_score?: number | null
  ai_reason?: string | null
  ai_error?: string | null
}

function expectedItems(turn: PerfInlineAccuracyTurn, mode: InlineScoreMode): string[] {
  if (turn.domain === 'workflow') return turn.gt_intents ?? []
  if ((mode === 'semantic' || mode === 'ai') && turn.gt_semantic_actions) return turn.gt_semantic_actions
  return turn.gt_actions ?? []
}

function modelItems(turn: PerfInlineAccuracyTurn, mode: InlineScoreMode): string[] {
  if (turn.domain === 'workflow') return turn.model_intent ? [turn.model_intent] : []
  if ((mode === 'semantic' || mode === 'ai') && turn.model_semantic_actions) return turn.model_semantic_actions
  return turn.model_actions ?? []
}

function formatList(items: string[], emptyLabel: string): string {
  return items.length ? items.join(', ') : emptyLabel
}

export function inlineAccuracyChartSpec(
  turns: InlineAccuracyChartTurn[],
  mode: InlineScoreMode = 'iou',
): ChartSpec | undefined {
  if (!turns.length) return undefined

  const ticks = turns.map((turn) => String(turn.turn))
  const points: Array<[string, number | null]> = []
  const pointDetails: Array<TooltipDetail[] | undefined> = []

  turns.forEach((turn, index) => {
    if (mode === 'ai') {
      points.push([ticks[index], turn.ai_score != null ? Number((turn.ai_score * 100).toFixed(2)) : null])
    } else {
      const activeScore = mode === 'semantic' && turn.semantic_score != null ? turn.semantic_score : turn.score
      points.push([ticks[index], Number((activeScore * 100).toFixed(2))])
    }

    const expected = formatList(expectedItems(turn, mode), '(none)')
    const actual = turn.missing ? 'MISSING' : formatList(modelItems(turn, mode), '(none)')
    const convLabel = (turn.repeat ?? 1) > 1 ? `${turn.conversation_id} #${turn.repeat}` : turn.conversation_id

    const details: TooltipDetail[] = [
      `Conversation: ${convLabel}`,
      ...(turn.dataset_turn != null && turn.dataset_turn !== turn.turn ? [`Dataset Msg: #${turn.dataset_turn}`] : []),
      { label: 'Domain:', code: turn.domain },
      `Expected: ${expected}`,
      `Model: ${actual}`,
    ]
    if (mode === 'ai') {
      if (turn.ai_grade != null && turn.ai_score != null) {
        details.push(`AI Grade: ${turn.ai_grade}/3 (${(turn.ai_score * 100).toFixed(1)}%)`)
      } else if (turn.ai_error) {
        details.push(`AI Judge Error: ${turn.ai_error.slice(0, 140)}`)
      } else {
        details.push('AI Judge: Not evaluated')
      }
      if (turn.ai_reason) {
        const snippet = turn.ai_reason.length > 180 ? `${turn.ai_reason.slice(0, 180)}…` : turn.ai_reason
        details.push(`Reason: ${snippet}`)
      }
      if (turn.semantic_score != null) details.push(`Semantic Score: ${(turn.semantic_score * 100).toFixed(1)}%`)
      details.push(`Raw IoU: ${(turn.score * 100).toFixed(1)}%`)
    } else {
      if (turn.ai_grade != null && turn.ai_score != null) {
        details.push(`AI Judge: ${turn.ai_grade}/3 (${(turn.ai_score * 100).toFixed(1)}%)`)
      }
      if (turn.semantic_score != null) {
        if (mode === 'semantic') {
          details.push(`Raw IoU: ${(turn.score * 100).toFixed(1)}%`)
        } else {
          details.push(`Semantic Score: ${(turn.semantic_score * 100).toFixed(1)}%`)
        }
      }
    }
    if (turn.completion_tokens != null) {
      details.push(`OSL: ${turn.completion_tokens.toLocaleString('en-US')} tokens`)
    }
    pointDetails.push(details)
  })

  const seriesName = mode === 'ai' ? 'AI Judge' : mode === 'semantic' ? 'Semantic Score' : 'Raw IoU'
  return {
    x: {
      label: 'Turn',
      ticks,
      pointDetails,
    },
    panels: [
      {
        left: 'Score (%)',
        range: [0, 100],
        series: [
          {
            name: seriesName,
            kind: 'bar',
            color: '#27727B',
            themeColors: { light: '#27727B', dark: '#34D399' },
            unit: '%',
            decimals: 1,
            points,
          },
        ],
      },
    ],
  }
}
