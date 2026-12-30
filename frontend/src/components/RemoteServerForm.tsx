import { useState } from 'react'
import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'
import { Link } from 'react-router-dom'
import { z } from 'zod'
import { Button } from '@/components/ui/button'
import { Card, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { TokenHeaderHint } from '@/components/UpstreamSettings'
import { serversApi } from '@/lib/api'
import { DEFAULT_TOKEN_HEADER } from '@/lib/upstream'

const schema = z.object({
  name: z.string().regex(/^[a-z0-9][a-z0-9_-]{1,62}[a-z0-9]$/, 'Use 3–64 lowercase letters, numbers, hyphens, or underscores.'),
  description: z.string().max(500),
  url: z.url({ protocol: /^https?$/ }),
  transport: z.enum(['streamable-http', 'sse']),
  token: z.string(),
  token_header: z.string().trim(),
  rate_limit_rpm: z.number().int().min(0).max(100000),
  require_api_key: z.boolean(),
  auto_start: z.boolean(),
})

export function RemoteServerForm() {
  const [created, setCreated] = useState<string | null>(null)
  const [error, setError] = useState('')
  const { register, handleSubmit, resetField, formState: { errors, isSubmitting } } = useForm<z.infer<typeof schema>>({
    resolver: zodResolver(schema),
    defaultValues: {
      name: '', description: '', url: '', transport: 'streamable-http', token: '', token_header: DEFAULT_TOKEN_HEADER,
      rate_limit_rpm: 0, require_api_key: true, auto_start: true,
    },
  })

  const submit = handleSubmit(async ({ name, description, auto_start, token, token_header, ...remote }) => {
    setError('')
    try {
      await serversApi.createProxy({ name, description, auto_start, remote: { ...remote, token: token || undefined, token_header: token_header || undefined } })
      resetField('token')
      setCreated(name)
      if (auto_start) await serversApi.start(name)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to register remote server')
    }
  })

  return (
    <Card>
      <CardHeader><CardTitle>Remote MCP server</CardTitle></CardHeader>
      <form className="grid gap-4 text-sm" onSubmit={submit}>
        <label className="grid gap-1">
          Server name
          <Input placeholder="remote-server" required {...register('name')} />
        </label>
        <label className="grid gap-1">
          Description (optional)
          <Input maxLength={500} {...register('description')} />
        </label>
        <label className="grid gap-1">
          Upstream URL
          <Input placeholder="https://example.com/mcp" type="url" required {...register('url')} />
        </label>
        <label className="grid gap-1">
          Transport
          <Select {...register('transport')}>
            <option value="streamable-http">Streamable HTTP</option>
            <option value="sse">Legacy HTTP + SSE</option>
          </Select>
        </label>
        <label className="grid gap-1">
          Upstream bearer token (optional)
          <Input type="password" autoComplete="new-password" {...register('token')} />
        </label>
        <div className="grid gap-1">
          <label htmlFor="new-token-header">Token header</label>
          <Input id="new-token-header" placeholder={DEFAULT_TOKEN_HEADER} {...register('token_header')} />
          <TokenHeaderHint />
        </div>
        <label className="grid gap-1">
          Tool calls per minute (0 for unlimited)
          <Input type="number" min={0} max={100000} required {...register('rate_limit_rpm', { valueAsNumber: true })} />
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" {...register('require_api_key')} />
          Require a hub API key
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" {...register('auto_start')} />
          Start after registration and on hub startup
        </label>
        {Object.values(errors).map((field, index) => (
          <p key={index} role="alert" className="text-red-600 dark:text-red-400">{field.message}</p>
        ))}
        {error && <p role="alert" className="whitespace-pre-wrap break-all text-red-600 dark:text-red-400">{error}</p>}
        {created && !isSubmitting && (
          <p role="status">
            Registered {created}. <Link className="underline" to="/servers">View servers</Link>
          </p>
        )}
        <div className="flex justify-end">
          <Button type="submit" loading={isSubmitting} disabled={created !== null}>Register proxy</Button>
        </div>
      </form>
    </Card>
  )
}
