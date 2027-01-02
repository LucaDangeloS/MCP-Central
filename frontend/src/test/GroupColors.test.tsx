import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { configApi, groupsApi, serversApi, type Group } from '@/lib/api'
import Groups from '@/pages/Groups'

const meta = { timestamp: '' }
const group: Group = {
  id: 1, name: 'home', description: '', require_api_key: false, api_key_required: false, api_key_count: 0, hidden_tools: [], rate_limit_rpm: 0,
  color: 'blue', can_edit: true, created_at: '', updated_at: '',
}

const show = async (shown: Group) => {
  vi.spyOn(groupsApi, 'list').mockResolvedValue({ data: [shown], meta })
  vi.spyOn(serversApi, 'list').mockResolvedValue({ data: [], meta })
  vi.spyOn(configApi, 'get').mockResolvedValue({ data: { service_url: 'http://hub.test' }, meta })
  render(<Groups />)
  await screen.findByText('home')
}

describe('group colors', () => {
  beforeEach(() => vi.restoreAllMocks())

  it('saves a picked color and shows it', async () => {
    const update = vi.spyOn(groupsApi, 'update').mockResolvedValue({ data: { ...group, color: 'pink' }, meta })
    await show(group)
    fireEvent.click(screen.getByRole('button', { name: 'Change color of home, now blue' }))
    expect(screen.getByRole('button', { name: 'blue' })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'pink' }))
    expect(update).toHaveBeenCalledWith('home', { color: 'pink' })
    await waitFor(() => expect(screen.getByRole('button', { name: /now pink/ })).toBeInTheDocument())
  })

  it('explains a failed change, also to people who cannot create groups', async () => {
    vi.spyOn(groupsApi, 'update').mockRejectedValue(new Error('No connection'))
    await show(group)
    fireEvent.click(screen.getByRole('button', { name: /Change color/ }))
    fireEvent.click(screen.getByRole('button', { name: 'pink' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('No connection')
  })

  it('only shows the color to people who cannot edit the group', async () => {
    await show({ ...group, can_edit: false })
    expect(screen.getByRole('img', { name: 'Color: blue' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Change color/ })).not.toBeInTheDocument()
  })
})
