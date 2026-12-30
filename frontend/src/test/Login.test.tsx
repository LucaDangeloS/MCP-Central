import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { authApi, type LoginOptions } from '@/lib/api'
import Login from '@/pages/Login'
import { useAuthStore } from '@/store/auth'

const show = (options: LoginOptions, path = '/login') => {
  vi.spyOn(authApi, 'options').mockResolvedValue({ data: options, meta: { timestamp: '' } })
  render(<MemoryRouter initialEntries={[path]}><Login /></MemoryRouter>)
}

describe('Login', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    useAuthStore.getState().logout()
  })

  it('offers only single sign-on when the password login is off', async () => {
    show({ password_login: false, sso_name: 'Authentik', problem: null })
    expect(await screen.findByRole('button', { name: 'Sign in with Authentik' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument()
  })

  it('offers only the password without single sign-on', async () => {
    show({ password_login: true, sso_name: null, problem: null })
    expect(await screen.findByLabelText('Password')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Sign in with/ })).not.toBeInTheDocument()
  })

  it('explains a refused sign-in', async () => {
    show({ password_login: false, sso_name: 'Authentik', problem: null }, '/login?sso_error=not_allowed')
    expect(await screen.findByRole('alert')).toHaveTextContent('no access to MCP Central')
  })

  it('collects the session after returning from the provider', async () => {
    const collect = vi.spyOn(authApi, 'ssoSession').mockResolvedValue('the-token')
    show({ password_login: false, sso_name: 'Authentik', problem: null }, '/login?sso=done')
    await waitFor(() => expect(useAuthStore.getState().isAuthenticated).toBe(true))
    expect(collect).toHaveBeenCalledOnce()
  })
})
