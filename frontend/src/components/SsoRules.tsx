import { useCallback, useEffect, useState } from 'react'
import { Pencil, Plus, Trash2 } from 'lucide-react'
import { SsoRuleForm } from '@/components/SsoRuleForm'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader, CardTitle } from '@/components/ui/card'
import { groupsApi, serversApi, ssoApi, type Group, type Server, type SsoRule } from '@/lib/api'
import { describeScope, roleLabels } from '@/lib/ssoRules'

const iconButton = 'p-1.5 text-zinc-400 transition-colors dark:text-zinc-500'

export function SsoRules({ onChanged }: { onChanged: () => void }) {
  const [rules, setRules] = useState<SsoRule[]>([])
  const [adminGroups, setAdminGroups] = useState<string[]>([])
  const [groups, setGroups] = useState<Group[]>([])
  const [servers, setServers] = useState<Server[]>([])
  const [editing, setEditing] = useState<SsoRule | 'new' | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(
    () =>
      Promise.all([ssoApi.rules(), ssoApi.get(), groupsApi.list(), serversApi.list({ page_size: 200 })]).then(
        ([ruleResp, settingsResp, groupResp, serverResp]) => {
          setRules(ruleResp.data)
          setAdminGroups(settingsResp.data.admin_groups)
          setGroups(groupResp.data)
          setServers(serverResp.data)
        },
      ),
    [],
  )

  useEffect(() => {
    load().catch((e) => setError(e instanceof Error ? e.message : 'Failed to load the access rules'))
  }, [load])

  const remove = async (rule: SsoRule) => {
    if (!confirm(`Delete the access rule for '${rule.value}'? It applies immediately, also to people who are signed in.`)) return
    setError(null)
    try {
      await ssoApi.deleteRule(rule.id)
      await load()
      onChanged()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to delete the access rule')
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Access rules</CardTitle>
        {editing === null && (
          <Button size="sm" variant="secondary" onClick={() => setEditing('new')}>
            <Plus size={14} aria-hidden="true" /> Add rule
          </Button>
        )}
      </CardHeader>
      <div className="space-y-4">
        <p className="text-sm text-zinc-500 dark:text-zinc-400">
          Who can sign in with single sign-on, and what they can see or edit. People who match no rule cannot sign in.
          If several rules match, their access adds up, so a restriction only limits its own rule.
        </p>
        {error && <p role="alert" className="text-sm text-red-600 dark:text-red-400">{error}</p>}
        {editing !== null && (
          <SsoRuleForm
            key={editing === 'new' ? 'new' : editing.id}
            rule={editing === 'new' ? null : editing}
            groups={groups}
            servers={servers}
            onClose={() => setEditing(null)}
            onSaved={async () => {
              setEditing(null)
              await load()
              onChanged()
            }}
          />
        )}
        {rules.length + adminGroups.length === 0 && editing === null && (
          <p className="text-sm text-zinc-500">No rules yet, so nobody can sign in with single sign-on.</p>
        )}
        <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
          {adminGroups.map((name) => (
            <li key={`env-${name}`} className="py-3">
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <span className="font-medium text-zinc-900 dark:text-zinc-100">{name}</span>
                <Badge>group</Badge>
                <Badge variant="info">Admin</Badge>
              </div>
              <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">Set by the environment (SSO_ADMIN_GROUPS)</p>
            </li>
          ))}
          {rules.map((rule) => (
            <li key={rule.id} className="flex items-center justify-between gap-4 py-3">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2 text-sm">
                  <span className="break-all font-medium text-zinc-900 dark:text-zinc-100">{rule.value}</span>
                  <Badge>{rule.kind}</Badge>
                  <Badge variant={rule.role === 'admin' ? 'info' : 'default'}>{roleLabels[rule.role]}</Badge>
                </div>
                <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">{describeScope(rule, groups, servers)}</p>
              </div>
              <div className="flex shrink-0 gap-1">
                <button type="button" onClick={() => setEditing(rule)} aria-label={`Edit rule for ${rule.value}`} className={`${iconButton} hover:text-zinc-700 dark:hover:text-zinc-300`}>
                  <Pencil size={14} aria-hidden="true" />
                </button>
                <button type="button" onClick={() => remove(rule)} aria-label={`Delete rule for ${rule.value}`} className={`${iconButton} hover:text-red-600 dark:hover:text-red-400`}>
                  <Trash2 size={14} aria-hidden="true" />
                </button>
              </div>
            </li>
          ))}
        </ul>
      </div>
    </Card>
  )
}
