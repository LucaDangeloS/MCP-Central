import { create } from 'zustand'
import { authApi, setToken, clearToken, getToken, type Me } from '@/lib/api'

interface AuthState {
  isAuthenticated: boolean
  me: Me | null
  login: (token: string) => void
  loadMe: () => Promise<void>
  logout: () => void
}

export const useAuthStore = create<AuthState>((set) => ({
  isAuthenticated: !!getToken(),
  me: null,
  login: (token: string) => {
    setToken(token)
    set({ isAuthenticated: true, me: null })
  },
  loadMe: async () => {
    const { data } = await authApi.me()
    set({ me: data })
  },
  logout: () => {
    clearToken()
    set({ isAuthenticated: false, me: null })
  },
}))

/** The server enforces this too; the UI only uses it to hide what would be refused. */
export const useIsAdmin = () => useAuthStore((s) => s.me?.role === 'admin')
