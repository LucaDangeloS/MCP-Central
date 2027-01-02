import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ApiKeySetting } from '@/components/ApiKeySetting'

describe('API key setting', () => {
  it('is a normal setting while there are no keys', () => {
    const onChange = vi.fn()
    render(<ApiKeySetting kind="server" keyCount={0} checked={false} onChange={onChange} />)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Require API key' }))
    expect(onChange).toHaveBeenCalledWith(true)
  })

  it('is on and locked while there are keys, and still shows the setting itself', () => {
    const onChange = vi.fn()
    render(<ApiKeySetting kind="group" keyCount={2} checked={false} onChange={onChange} />)
    const locked = screen.getByRole('checkbox', { name: 'Require API key' })
    expect(locked).toBeChecked()
    expect(locked).toBeDisabled()
    expect(screen.getByText('On, because this group has 2 API keys.')).toBeInTheDocument()
    const keep = screen.getByRole('checkbox', { name: 'Keep it on after the last key is deleted' })
    expect(keep).not.toBeChecked()
    fireEvent.click(keep)
    expect(onChange).toHaveBeenCalledWith(true)
  })
})
