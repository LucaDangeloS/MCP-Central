import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { groupsApi, keysApi, serversApi, type ApiKey, type Group, type Server } from '@/lib/api'
import { groupColors } from '@/lib/groupColors'
import ApiKeys from '@/pages/ApiKeys'

const meta = { timestamp: '' }
const key: ApiKey = {
  id: 1, label: 'team key', description: '', key_prefix: 'abcd1234', group_id: 1, server_id: null,
  created_at: '2027-01-01T10:00:00Z', last_used_at: null, owner_name: null, deleted_at: null,
}
const group: Group = {
  id: 1, name: 'home', description: '', require_api_key: false, api_key_required: true, api_key_count: 1, hidden_tools: [], rate_limit_rpm: 0,
  color: 'pink', can_edit: true, created_at: '', updated_at: '',
}

beforeEach(() => vi.restoreAllMocks())

it('shows the group color on group keys only', async () => {
  const keys = [key, { ...key, id: 2, label: 'car key', group_id: null, server_id: 1 }]
  vi.spyOn(keysApi, 'list').mockResolvedValue({ data: keys, meta })
  vi.spyOn(groupsApi, 'list').mockResolvedValue({ data: [group], meta })
  vi.spyOn(serversApi, 'list').mockResolvedValue({ data: [{ id: 1, name: 'cars-mcp' } as Server], meta })
  render(<ApiKeys />)
  await screen.findByText('team key')
  const chip = screen.getAllByText('home').find((element) => element.tagName !== 'OPTION')
  expect(chip).toHaveClass(...groupColors.pink.chip.split(' '))
  expect(screen.getByText('server: cars-mcp')).toBeInTheDocument()
})

it.each([
  ['the last key', {}, true],
  ['one of several', { api_key_count: 2 }, false],
  ['the last key of a group that stays protected', { require_api_key: true }, false],
])('warns about opening the endpoint only when needed: %s', async (_case, change, warns) => {
  vi.spyOn(keysApi, 'list').mockResolvedValue({ data: [key], meta })
  vi.spyOn(groupsApi, 'list').mockResolvedValue({ data: [{ ...group, ...change }], meta })
  vi.spyOn(serversApi, 'list').mockResolvedValue({ data: [], meta })
  const ask = vi.spyOn(window, 'confirm').mockReturnValue(false)
  render(<ApiKeys />)
  fireEvent.click(await screen.findByRole('button', { name: 'Revoke API key team key' }))
  expect(ask.mock.calls[0][0]?.includes("last key for 'home'")).toBe(warns)
})
