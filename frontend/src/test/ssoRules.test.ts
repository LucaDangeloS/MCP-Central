import { describe, expect, it } from 'vitest'
import type { SsoRuleInput } from '@/lib/api'
import { describeScope, grantLevel, withGrant } from '@/lib/ssoRules'

const rule: SsoRuleInput = { kind: 'group', value: 'staff', role: 'user', everything: 'none', groups: [], servers: [] }

describe('access rules', () => {
  it('sets, changes and removes a grant', () => {
    let grants = withGrant([], 1, 'view')
    grants = withGrant(grants, 2, 'edit')
    expect([grantLevel(grants, 1), grantLevel(grants, 2), grantLevel(grants, 3)]).toEqual(['view', 'edit', 'none'])
    grants = withGrant(grants, 1, 'edit')
    expect(grants).toHaveLength(2)
    expect(withGrant(grants, 1, 'none')).toEqual([{ id: 2, can_edit: true }])
  })

  it('describes the scope', () => {
    const scoped = { ...rule, groups: [{ id: 1, can_edit: true }], servers: [{ id: 7, can_edit: false }] }
    expect(describeScope(scoped, [{ id: 1, name: 'home' }], [{ id: 7, name: 'cars' }])).toBe(
      'group home (edit), server cars (view)',
    )
    expect(describeScope({ ...rule, role: 'admin' }, [], [])).toBe('Everything')
    expect(describeScope(rule, [], [])).toContain('Nothing')
  })
})
