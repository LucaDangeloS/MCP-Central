import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { sameOrigin, type UpstreamValues } from '@/lib/upstream'
import type { Server } from '@/lib/api'

const hintClass = 'text-xs text-zinc-500 dark:text-zinc-400'

/** Connection to the server behind a proxy. The saved token is never sent to the browser. */
export function UpstreamSettings({
  server,
  values,
  onChange,
}: {
  server: Server
  values: UpstreamValues
  onChange: (values: UpstreamValues) => void
}) {
  const set = (patch: Partial<UpstreamValues>) => onChange({ ...values, ...patch })
  const needsToken =
    server.upstream_token_set && !values.token && !values.removeToken && !sameOrigin(values.url, server.upstream_url ?? '')

  return (
    <>
      <label className="grid gap-1">
        Upstream URL
        <Input type="url" required placeholder="https://example.com/mcp" value={values.url} onChange={(event) => set({ url: event.target.value })} />
      </label>
      <label className="grid gap-1">
        Transport
        <Select value={values.transport} onChange={(event) => set({ transport: event.target.value as UpstreamValues['transport'] })}>
          <option value="streamable-http">Streamable HTTP</option>
          <option value="sse">Legacy HTTP + SSE</option>
        </Select>
      </label>
      <div className="grid gap-1">
        <label htmlFor="upstream-token">Upstream bearer token</label>
        <Input
          id="upstream-token"
          type="password"
          autoComplete="new-password"
          placeholder={server.upstream_token_set ? 'Saved. Enter a new token to replace it.' : 'No token saved'}
          value={values.token}
          disabled={values.removeToken}
          onChange={(event) => set({ token: event.target.value })}
        />
        {needsToken && (
          <p role="alert" className="text-xs text-amber-700 dark:text-amber-300">
            The URL is on a different host. Enter the token again or remove it, so that the saved one is not sent there.
          </p>
        )}
      </div>
      {server.upstream_token_set && (
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={values.removeToken} onChange={(event) => set({ removeToken: event.target.checked })} />
          Remove the saved token
        </label>
      )}
      <div className="grid gap-1">
        <label htmlFor="upstream-token-header">Token header</label>
        <Input id="upstream-token-header" placeholder="Authorization" value={values.tokenHeader} onChange={(event) => set({ tokenHeader: event.target.value })} />
        <TokenHeaderHint />
      </div>
      {server.status === 'running' && <p className={hintClass}>Restart the server to use a changed connection.</p>}
    </>
  )
}

export function TokenHeaderHint() {
  return (
    <span className={hintClass}>
      Authorization sends &quot;Bearer&quot; and the token. Any other header, such as X-API-Key, sends the token alone.
    </span>
  )
}
