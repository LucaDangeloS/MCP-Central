import type { AccessLevel, Role, SsoGrant, SsoRuleInput } from '@/lib/api'

export const roleLabels: Record<Role, string> = { admin: 'Admin', user: 'User', viewer: 'Viewer' }

export const roleHints: Record<Role, string> = {
  admin: 'Full control of the hub, including these settings.',
  user: 'Sees the groups and servers allowed below, makes personal API keys for them, and can start, stop and adjust those marked Edit.',
  viewer: 'Sees the groups and servers allowed below with their logs. Cannot change anything or make API keys.',
}

export const levelLabels: Record<AccessLevel, string> = { none: 'No access', view: 'View', edit: 'Edit' }

const rank: Record<AccessLevel, number> = { none: 0, view: 1, edit: 2 }

/** The level a rule sets for this group or server itself, or null if it follows the default. */
export const ownLevel = (grants: SsoGrant[], id: number): AccessLevel | null =>
  grants.find((item) => item.id === id)?.level ?? null

export const withLevel = (grants: SsoGrant[], id: number, level: AccessLevel | null): SsoGrant[] => {
  const others = grants.filter((item) => item.id !== id)
  return level === null ? others : [...others, { id, level }]
}

/** What a server gets from its groups. Mirrors `Scope.server_level` in hub/auth/access.py. */
export function levelFromGroups(everything: AccessLevel, groups: SsoGrant[], groupIds: number[]): AccessLevel {
  const levels = groups.filter((item) => groupIds.includes(item.id)).map((item) => item.level)
  const restrictions = levels.filter((level) => level === 'none' || rank[level] < rank[everything])
  if (restrictions.length > 0) return restrictions.reduce((a, b) => (rank[b] < rank[a] ? b : a))
  return levels.reduce((a, b) => (rank[b] > rank[a] ? b : a), everything)
}

type Named = { id: number; name: string }

/** One line that says what a rule gives access to. */
export function describeScope(rule: SsoRuleInput, groups: Named[], servers: Named[]): string {
  if (rule.role === 'admin') return 'Everything'
  const describe = (grants: SsoGrant[], items: Named[], kind: string) =>
    grants.map((grant) => {
      const name = items.find((item) => item.id === grant.id)?.name ?? `#${grant.id}`
      return `${kind} ${name} (${levelLabels[grant.level].toLowerCase()})`
    })
  const own = [...describe(rule.groups, groups, 'group'), ...describe(rule.servers, servers, 'server')].join(', ')
  if (rule.everything !== 'none') {
    return `Everything (${rule.everything})${own && `, except ${own}`}`
  }
  const givesAccess = [...rule.groups, ...rule.servers].some((grant) => grant.level !== 'none')
  return givesAccess ? own : 'Nothing: what it gave access to was deleted'
}
