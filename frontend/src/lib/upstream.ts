import type { Server, ServerUpdate } from '@/lib/api'

export const DEFAULT_TOKEN_HEADER = 'Authorization'

export interface UpstreamValues {
  url: string
  transport: 'streamable-http' | 'sse'
  token: string
  removeToken: boolean
  tokenHeader: string
}

export const toUpstreamValues = (server: Server): UpstreamValues => ({
  url: server.upstream_url ?? '',
  transport: server.upstream_transport ?? 'streamable-http',
  token: '',
  removeToken: false,
  tokenHeader: server.upstream_token_header,
})

export function sameOrigin(first: string, second: string): boolean {
  if (!URL.canParse(first) || !URL.canParse(second)) return true // incomplete input, nothing to compare yet
  return new URL(first).origin === new URL(second).origin
}

/** The token is only included when it is replaced or removed; leaving it out keeps the saved one. */
export function toUpstreamUpdate(values: UpstreamValues): ServerUpdate {
  return {
    upstream_url: values.url.trim(),
    upstream_transport: values.transport,
    upstream_token_header: values.tokenHeader.trim() || DEFAULT_TOKEN_HEADER,
    ...(values.removeToken ? { upstream_token: null } : values.token ? { upstream_token: values.token } : {}),
  }
}
