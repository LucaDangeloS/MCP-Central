import { useCallback, useEffect, useState } from 'react'
import { Trash2 } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader, CardTitle } from '@/components/ui/card'
import { ssoApi, type SsoUser } from '@/lib/api'
import { roleLabels } from '@/lib/ssoRules'
import { formatDate } from '@/lib/utils'
import { useAuthStore } from '@/store/auth'

const PAGE_SIZE = 50

export function SsoUsers() {
  const myId = useAuthStore((s) => s.me?.user_id)
  const [users, setUsers] = useState<SsoUser[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(
    () =>
      ssoApi.users(page).then((response) => {
        setUsers(response.data)
        setTotal(response.meta.total ?? 0)
      }),
    [page],
  )

  useEffect(() => {
    load().catch((e) => setError(e instanceof Error ? e.message : 'Failed to load the users'))
  }, [load])

  const run = async (action: () => Promise<unknown>) => {
    setError(null)
    try {
      await action()
      await load()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to change the user')
    }
  }

  const remove = (user: SsoUser) => {
    if (!confirm(`Delete '${user.username}' and their API keys? They can sign in again while a rule matches; block them to keep them out. Groups and servers left without any key become public, unless they are set to require one.`)) return
    void run(() => ssoApi.deleteUser(user.id))
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Users</CardTitle>
      </CardHeader>
      {error && <p role="alert" className="mb-3 text-sm text-red-600 dark:text-red-400">{error}</p>}
      {users.length === 0 ? (
        <p className="text-sm text-zinc-500">People appear here after they first sign in with single sign-on.</p>
      ) : (
        <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
          {users.map((user) => (
            <li key={user.id} className="flex items-center justify-between gap-4 py-3">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2 text-sm">
                  <span className="font-medium text-zinc-900 dark:text-zinc-100">{user.name || user.username}</span>
                  {user.blocked ? (
                    <Badge variant="error">Blocked</Badge>
                  ) : user.role ? (
                    <Badge variant={user.role === 'admin' ? 'info' : 'default'}>{roleLabels[user.role]}</Badge>
                  ) : (
                    <Badge variant="warning">No matching rule</Badge>
                  )}
                  {user.id === myId && <span className="text-xs text-zinc-500">You</span>}
                </div>
                <p className="mt-0.5 break-words text-xs text-zinc-500 dark:text-zinc-400">
                  {user.username}
                  {user.email && ` · ${user.email}${user.email_verified ? '' : ' (unverified)'}`}
                  {` · Last sign-in ${formatDate(user.last_login_at)}`}
                </p>
                <p className="mt-0.5 break-words text-xs text-zinc-500 dark:text-zinc-400">
                  Provider groups: {user.groups.join(', ') || 'none'}
                </p>
              </div>
              {user.id !== myId && (
                <div className="flex shrink-0 items-center gap-1">
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={`${user.blocked ? 'Unblock' : 'Block'} ${user.username}`}
                    onClick={() => run(() => ssoApi.setBlocked(user.id, !user.blocked))}
                  >
                    {user.blocked ? 'Unblock' : 'Block'}
                  </Button>
                  <Button size="sm" variant="ghost" aria-label={`Delete ${user.username}`} onClick={() => remove(user)}>
                    <Trash2 size={14} aria-hidden="true" />
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {total > PAGE_SIZE && (
        <div className="mt-3 flex items-center gap-3 text-sm text-zinc-500">
          <Button size="sm" variant="secondary" disabled={page === 1} onClick={() => setPage(page - 1)}>Previous</Button>
          <span>Page {page} of {Math.ceil(total / PAGE_SIZE)}</span>
          <Button size="sm" variant="secondary" disabled={page * PAGE_SIZE >= total} onClick={() => setPage(page + 1)}>Next</Button>
        </div>
      )}
    </Card>
  )
}
