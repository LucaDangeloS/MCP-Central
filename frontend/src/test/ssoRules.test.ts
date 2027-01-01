import { describe, expect, it } from 'vitest'
import type { AccessLevel, SsoRuleInput } from '@/lib/api'
import { describeScope, levelFromGroups, ownLevel, withLevel } from '@/lib/ssoRules'

const rule: SsoRuleInput = { kind: 'group', value: 'staff', role: 'user', everything: 'none', groups: [], servers: [] }

describe('access rules', () => {
  it('sets, changes and removes an exception', () => {
    let grants = withLevel([], 1, 'none')
    grants = withLevel(grants, 2, 'edit')
    expect([ownLevel(grants, 1), ownLevel(grants, 2), ownLevel(grants, 3)]).toEqual(['none', 'edit', null])
    grants = withLevel(grants, 1, 'view')
    expect(grants).toHaveLength(2)
    expect(withLevel(grants, 1, null)).toEqual([{ id: 2, level: 'edit' }])
  })

  // The same cases as test_the_most_specific_setting_counts in tests/unit/test_access.py
  it.each<[AccessLevel, Record<number, AccessLevel>, AccessLevel]>([
    ['view', { 10: 'none' }, 'none'],
    ['view', { 11: 'none' }, 'view'],
    ['edit', { 10: 'view' }, 'view'],
    ['view', { 10: 'edit' }, 'edit'],
    ['view', { 10: 'none', 20: 'edit' }, 'none'],
    ['edit', { 10: 'view', 20: 'edit' }, 'view'],
    ['none', { 10: 'view', 20: 'edit' }, 'edit'],
    ['none', { 10: 'none', 20: 'edit' }, 'none'],
  ])('with %s for everything and %o for groups, a server in both gets %s', (everything, groups, expected) => {
    const grants = Object.entries(groups).map(([id, level]) => ({ id: Number(id), level }))
    expect(levelFromGroups(everything, grants, [10, 20])).toBe(expected)
  })

  it('describes the scope', () => {
    const groups = [{ id: 1, name: 'home' }]
    const servers = [{ id: 7, name: 'cars' }]
    const own = { ...rule, groups: [{ id: 1, level: 'edit' as const }], servers: [{ id: 7, level: 'none' as const }] }
    expect(describeScope(own, groups, servers)).toBe('group home (edit), server cars (no access)')
    const restricted = { ...rule, everything: 'view' as const, groups: [{ id: 1, level: 'none' as const }] }
    expect(describeScope(restricted, groups, servers)).toBe('Everything (view), except group home (no access)')
    expect(describeScope({ ...rule, everything: 'view' }, groups, servers)).toBe('Everything (view)')
    expect(describeScope({ ...rule, role: 'admin' }, [], [])).toBe('Everything')
    expect(describeScope({ ...rule, servers: own.servers }, groups, servers)).toContain('Nothing')
  })
})
