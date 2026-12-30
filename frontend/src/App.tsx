import { useEffect, useState } from 'react'
import { BrowserRouter, Routes, Route, Navigate, Outlet } from 'react-router-dom'
import { useAuthStore, useIsAdmin } from '@/store/auth'
import { Layout } from '@/components/Layout'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import Login from '@/pages/Login'
import Dashboard from '@/pages/Dashboard'
import Servers from '@/pages/Servers'
import Groups from '@/pages/Groups'
import ApiKeys from '@/pages/ApiKeys'
import Logs from '@/pages/Logs'
import Upload from '@/pages/Upload'
import Endpoints from '@/pages/Endpoints'
import Settings from '@/pages/Settings'

function RequireAuth({ children }: { children: React.ReactNode }) {
  const { isAuthenticated, me, loadMe } = useAuthStore()
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!isAuthenticated || me) return
    loadMe().catch((e) => setError(e instanceof Error ? e.message : 'Failed to load your account'))
  }, [isAuthenticated, me, loadMe])

  if (!isAuthenticated) return <Navigate to="/login" replace />
  if (!me) return <p role="status" className="p-6 text-sm text-zinc-500">{error ?? 'Loading...'}</p>
  return <>{children}</>
}

function RequireAdmin() {
  return useIsAdmin() ? <Outlet /> : <Navigate to="/" replace />
}

function RequireKeyHolder() {
  const role = useAuthStore((s) => s.me?.role)
  return role === 'viewer' ? <Navigate to="/" replace /> : <Outlet />
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route
          path="/"
          element={
            <RequireAuth>
              <Layout />
            </RequireAuth>
          }
        >
          <Route index element={<ErrorBoundary><Dashboard /></ErrorBoundary>} />
          <Route path="servers" element={<ErrorBoundary><Servers /></ErrorBoundary>} />
          <Route path="groups" element={<ErrorBoundary><Groups /></ErrorBoundary>} />
          <Route element={<RequireKeyHolder />}>
            <Route path="keys" element={<ErrorBoundary><ApiKeys /></ErrorBoundary>} />
          </Route>
          <Route path="logs" element={<ErrorBoundary><Logs /></ErrorBoundary>} />
          <Route path="endpoints" element={<ErrorBoundary><Endpoints /></ErrorBoundary>} />
          <Route element={<RequireAdmin />}>
            <Route path="upload" element={<ErrorBoundary><Upload /></ErrorBoundary>} />
            <Route path="settings" element={<ErrorBoundary><Settings /></ErrorBoundary>} />
          </Route>
        </Route>
      </Routes>
    </BrowserRouter>
  )
}
