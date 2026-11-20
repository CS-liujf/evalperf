/**
 * Provider/protocol resolution for the performance report identity block.
 *
 * Ported from the original dashboard (`src/domain/perf/providerResolution.ts`):
 * provider follows metadata → known-host detection → `Custom`; protocol is
 * resolved independently and defaults to `OpenAI-compatible`.
 */

export interface ProviderResolutionInput {
  basic_info?: Record<string, string> | null
  provider?: string | null
  protocol?: string | null
  api_host?: string | null
  api_type?: string | null
}

export interface ProviderResolution {
  provider: string
  protocol: string
  source: 'metadata' | 'host-detection' | 'custom-fallback'
}

const CUSTOM_PROVIDER = 'Custom'
const DEFAULT_PROTOCOL = 'OpenAI-compatible'

const KNOWN_HOSTS: Record<string, string> = {
  'dashscope.aliyuncs.com': 'DashScope',
  'dashscope-intl.aliyuncs.com': 'DashScope',
  'api.openai.com': 'OpenAI',
  'api.anthropic.com': 'Anthropic',
  'generativelanguage.googleapis.com': 'Google',
  'api.deepseek.com': 'DeepSeek',
  'api.moonshot.cn': 'Moonshot',
  'openrouter.ai': 'OpenRouter',
  'api.together.xyz': 'Together',
  'api.mistral.ai': 'Mistral',
  'api.groq.com': 'Groq',
}

function readInfo(basicInfo: Record<string, string> | null | undefined, key: string): string | undefined {
  const raw = basicInfo?.[key]
  if (typeof raw !== 'string') return undefined
  const trimmed = raw.trim()
  return trimmed.length > 0 ? trimmed : undefined
}

function extractHost(apiUrl: string | undefined): string | undefined {
  if (!apiUrl) return undefined
  for (const candidate of [apiUrl, `http://${apiUrl}`]) {
    try {
      const { hostname } = new URL(candidate)
      if (hostname) return hostname.toLowerCase()
    } catch {
      // Try the next candidate form.
    }
  }
  return undefined
}

function detectProviderFromHost(apiUrl: string | undefined): string | undefined {
  const host = extractHost(apiUrl)
  if (!host) return undefined
  for (const [knownHost, provider] of Object.entries(KNOWN_HOSTS)) {
    if (host === knownHost || host.endsWith(`.${knownHost}`)) return provider
  }
  return undefined
}

function resolveProtocol(input: ProviderResolutionInput): string {
  const explicit = input.protocol?.trim() || readInfo(input.basic_info, 'Protocol')
  if (explicit) return explicit
  if (input.api_type === 'systemone') return 'System One'
  if (input.api_type === 'autotrust') return 'AutoTrust /decide'
  return DEFAULT_PROTOCOL
}

export function resolveProvider(input: ProviderResolutionInput): ProviderResolution {
  const metaProvider = input.provider?.trim() || readInfo(input.basic_info, 'Provider')
  if (metaProvider) return { provider: metaProvider, protocol: resolveProtocol(input), source: 'metadata' }
  const hostProvider = detectProviderFromHost(readInfo(input.basic_info, 'API URL') || input.api_host || undefined)
  if (hostProvider) return { provider: hostProvider, protocol: resolveProtocol(input), source: 'host-detection' }
  return { provider: CUSTOM_PROVIDER, protocol: resolveProtocol(input), source: 'custom-fallback' }
}
