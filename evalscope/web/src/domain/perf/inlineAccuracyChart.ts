/**
 * Per-turn score bar chart for the Inline Accuracy section of a perf report.
 */
import type { PerfInlineAccuracyTurn } from '../../api/generated/contracts'
import type { ChartSpec, TooltipDetail } from '../../charts/spec'

function expectedItems(turn: PerfInlineAccuracyTurn): string[] {
  if (turn.domain === 'workflow') return turn.gt_intents ?? []
  return turn.gt_actions ?? []
}

function modelItems(turn: PerfInlineAccuracyTurn): string[] {
  if (turn.domain === 'workflow') return turn.model_intent ? [turn.model_intent] : []
  return turn.model_actions ?? []
}

function formatList(items: string[], emptyLabel: string): string {
  return items.length ? items.join(', ') : emptyLabel
}

/** Build a clean tick list for `count` turns (same spacing policy as requestAxis). */
function turnAxisTicks(count: number): number[] {
  const last = Math.max(count, 1)
  const target = Math.ceil(last / 10)
  const magnitude = 10 ** (String(target).length - 1)
  const step =
    [1, 2, 5, 10].map((multiple) => multiple * magnitude).find((candidate) => candidate >= target) ?? 10 * magnitude
  const ticks: number[] = []
  if (step > 1) ticks.push(1)
  for (let tick = step; tick <= last; tick += step) ticks.push(tick)
  return ticks
}

export function inlineAccuracyChartSpec(turns: PerfInlineAccuracyTurn[]): ChartSpec | undefined {
  if (!turns.length) return undefined

  const points: Array<[number, number]> = []
  const pointDetails: Array<TooltipDetail[] | undefined> = []

  turns.forEach((turn, index) => {
    points.push([index + 1, Number((turn.score * 100).toFixed(2))])
    const expected = formatList(expectedItems(turn), '(none)')
    const actual = turn.missing ? 'MISSING' : formatList(modelItems(turn), '(none)')
    const turnRef = turn.client_turn != null ? `${turn.conversation_id} (turn ${turn.turn})` : turn.conversation_id
    pointDetails.push([
      `Conversation: ${turnRef}`,
      { label: 'Domain:', code: turn.domain },
      `Expected: ${expected}`,
      `Model: ${actual}`,
    ])
  })

  return {
    x: {
      label: 'Scored Turn',
      ticks: turnAxisTicks(turns.length),
      range: [1, Math.max(turns.length, 2)],
      pointDetails,
    },
    panels: [
      {
        left: 'Score (%)',
        range: [0, 100],
        series: [
          {
            name: 'Inline Score',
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
