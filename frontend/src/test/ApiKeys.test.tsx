import { render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { groupsApi, keysApi, serversApi, type ApiKey, type Group, type Server } from '@/lib/api'
import { groupColors } from '@/lib/groupColors'
import ApiKeys from '@/pages/ApiKeys'

const meta = { timestamp: '' }
const key: ApiKey = {
  id: 1, label: 'team key', description: '', key_prefix: 'abcd1234', group_id: 1, server_id: null,
  created_at: '2027-01-01T10:00:00Z', last_used_at: null, owner_name: null, deleted_at: null,
}
const group: Group = {
  id: 1, name: 'home', description: '', require_api_key: true, hidden_tools: [], rate_limit_rpm: 0,
  color: 'pink', can_edit: true, created_at: '', updated_at: '',
}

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
