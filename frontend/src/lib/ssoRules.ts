import type { Role, SsoGrant, SsoRuleInput } from '@/lib/api'

export const roleLabels: Record<Role, string> = { admin: 'Admin', user: 'User', viewer: 'Viewer' }

export const roleHints: Record<Role, string> = {
  admin: 'Full control of the hub, including these settings.',
  user: 'Sees the chosen groups and servers, makes personal API keys for them, and can start, stop and adjust those marked Edit.',
  viewer: 'Sees the chosen groups and servers with their logs. Cannot change anything or make API keys.',
}

export type GrantLevel = 'none' | 'view' | 'edit'

export const grantLevel = (grants: SsoGrant[], id: number): GrantLevel => {
  const grant = grants.find((item) => item.id === id)
  if (!grant) return 'none'
  return grant.can_edit ? 'edit' : 'view'
}

export const withGrant = (grants: SsoGrant[], id: number, level: GrantLevel): SsoGrant[] => {
  const others = grants.filter((item) => item.id !== id)
  return level === 'none' ? others : [...others, { id, can_edit: level === 'edit' }]
}

type Named = { id: number; name: string }

/** One line that says what a rule gives access to. */
export function describeScope(rule: SsoRuleInput, groups: Named[], servers: Named[]): string {
  if (rule.role === 'admin') return 'Everything'
  const parts: string[] = []
  if (rule.everything !== 'none') parts.push(rule.everything === 'edit' ? 'Everything (edit)' : 'Everything (view)')
  const add = (grants: SsoGrant[], items: Named[], kind: string) => {
    for (const grant of grants) {
      const name = items.find((item) => item.id === grant.id)?.name ?? `#${grant.id}`
      parts.push(`${kind} ${name} (${grant.can_edit ? 'edit' : 'view'})`)
    }
  }
  add(rule.groups, groups, 'group')
  add(rule.servers, servers, 'server')
  return parts.join(', ') || 'Nothing: what it gave access to was deleted'
}
