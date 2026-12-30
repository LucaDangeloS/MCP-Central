import { describe, expect, it } from 'vitest'
import { sameOrigin, toUpstreamUpdate, type UpstreamValues } from '@/lib/upstream'

const values: UpstreamValues = {
  url: ' https://example.com/mcp ', transport: 'sse', token: '', removeToken: false, tokenHeader: ' X-API-Key ',
}

describe('upstream settings', () => {
  it('keeps the saved token unless it is replaced or removed', () => {
    const update = toUpstreamUpdate(values)
    expect(update).toEqual({
      upstream_url: 'https://example.com/mcp', upstream_transport: 'sse', upstream_token_header: 'X-API-Key',
    })
    expect(toUpstreamUpdate({ ...values, token: 'new' }).upstream_token).toBe('new')
    expect(toUpstreamUpdate({ ...values, token: 'new', removeToken: true }).upstream_token).toBeNull()
  })

  it('goes back to the default header when it is cleared', () => {
    expect(toUpstreamUpdate({ ...values, tokenHeader: ' ' }).upstream_token_header).toBe('Authorization')
  })

  it('notices a different host, but not a different path or unfinished input', () => {
    expect(sameOrigin('https://a.test/mcp', 'https://a.test/v2')).toBe(true)
    expect(sameOrigin('https://b.test/mcp', 'https://a.test/mcp')).toBe(false)
    expect(sameOrigin('http://a.test/mcp', 'https://a.test/mcp')).toBe(false)
    expect(sameOrigin('https:/', 'https://a.test/mcp')).toBe(true)
  })
})
