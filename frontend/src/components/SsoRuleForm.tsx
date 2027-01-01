import { useState } from 'react'
import { zodResolver } from '@hookform/resolvers/zod'
import { useForm, useWatch } from 'react-hook-form'
import { z } from 'zod'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { ssoApi, type AccessLevel, type Group, type Server, type SsoGrant, type SsoRule } from '@/lib/api'
import { levelFromGroups, levelLabels, ownLevel, roleHints, withLevel } from '@/lib/ssoRules'

const labelClass = 'block text-sm font-medium text-zinc-800 dark:text-zinc-200'
const hintClass = 'text-xs text-zinc-500 dark:text-zinc-400'
const level = z.enum(['none', 'view', 'edit'])
const grant = z.object({ id: z.number(), level })
const schema = z
  .object({
    kind: z.enum(['group', 'email']),
    value: z.string().trim().min(1, 'Enter a group name or an email address'),
    role: z.enum(['admin', 'user', 'viewer']),
    everything: level,
    groups: z.array(grant),
    servers: z.array(grant),
  })
  .refine(
    (rule) =>
      rule.role === 'admin' ||
      rule.everything !== 'none' ||
      [...rule.groups, ...rule.servers].some((item) => item.level !== 'none'),
    { path: ['everything'], message: 'Give access to at least one group or MCP server' },
  )

export function SsoRuleForm({
  rule,
  groups,
  servers,
  onClose,
  onSaved,
}: {
  rule: SsoRule | null
  groups: Group[]
  servers: Server[]
  onClose: () => void
  onSaved: () => Promise<void>
}) {
  const [error, setError] = useState<string | null>(null)
  const { register, control, handleSubmit, setValue, formState: { errors, isSubmitting } } = useForm<z.infer<typeof schema>>({
    resolver: zodResolver(schema),
    defaultValues: rule ?? { kind: 'group', value: '', role: 'viewer', everything: 'none', groups: [], servers: [] },
  })
  const [kind, role, everything, groupGrants, serverGrants] = useWatch({
    control,
    name: ['kind', 'role', 'everything', 'groups', 'servers'],
  })

  const submit = handleSubmit(async (values) => {
    setError(null)
    try {
      await ssoApi.saveRule(rule?.id ?? null, values)
      await onSaved()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to save the access rule')
    }
  })

  // Viewers cannot edit, so an Edit chosen before switching the role counts as View.
  const shown = (value: AccessLevel): AccessLevel => (role === 'viewer' && value === 'edit' ? 'view' : value)
  const levels = (['none', 'view', 'edit'] as const)
    .filter((value) => role === 'user' || value !== 'edit')
    .map((value) => <option key={value} value={value}>{levelLabels[value]}</option>)

  const exceptions = <Item extends Group | Server>(
    field: 'groups' | 'servers',
    title: string,
    hint: string,
    items: Item[],
    grants: SsoGrant[],
    inherited: (item: Item) => AccessLevel,
  ) =>
    items.length > 0 && (
      <fieldset className="space-y-2">
        <legend className={labelClass}>{title}</legend>
        <p className={hintClass}>{hint}</p>
        <div className="max-h-56 space-y-1.5 overflow-y-auto pr-1">
          {items.map((item) => {
            const own = ownLevel(grants, item.id)
            return (
              <div key={item.id} className="flex items-center justify-between gap-3">
                <span className="min-w-0 truncate text-sm text-zinc-700 dark:text-zinc-300">{item.name}</span>
                <div className="w-44 shrink-0">
                  <Select
                    value={own === null ? '' : shown(own)}
                    onChange={(event) =>
                      setValue(field, withLevel(grants, item.id, (event.target.value || null) as AccessLevel | null))
                    }
                    aria-label={`Access to ${field === 'groups' ? 'group' : 'server'} ${item.name}`}
                    className={own === null ? 'py-1.5 text-xs text-zinc-500 dark:text-zinc-400' : 'py-1.5 text-xs font-medium'}
                  >
                    <option value="">Default ({levelLabels[shown(inherited(item))]})</option>
                    {levels}
                  </Select>
                </div>
              </div>
            )
          })}
        </div>
      </fieldset>
    )

  return (
    <form onSubmit={submit} aria-label={rule ? 'Edit access rule' : 'New access rule'} className="space-y-4 rounded-lg border border-zinc-200 p-4 dark:border-zinc-800">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <label htmlFor="rule-kind" className={labelClass}>Applies to</label>
          <Select id="rule-kind" {...register('kind')}>
            <option value="group">Members of a provider group</option>
            <option value="email">One email address</option>
          </Select>
        </div>
        <div className="space-y-1.5">
          <label htmlFor="rule-value" className={labelClass}>{kind === 'group' ? 'Group name' : 'Email address'}</label>
          <Input id="rule-value" placeholder={kind === 'group' ? 'mcp-users' : 'ana@example.com'} {...register('value')} />
          {errors.value && <p role="alert" className="text-xs text-red-600 dark:text-red-400">{errors.value.message}</p>}
        </div>
      </div>

      <div className="space-y-1.5">
        <label htmlFor="rule-role" className={labelClass}>Role</label>
        <Select id="rule-role" {...register('role')}>
          <option value="viewer">Viewer</option>
          <option value="user">User</option>
          <option value="admin">Admin</option>
        </Select>
        <p className={hintClass}>{roleHints[role]}</p>
      </div>

      {role !== 'admin' && (
        <>
          <div className="space-y-1.5">
            <label htmlFor="rule-everything" className={labelClass}>Default access to all groups and servers, including future ones</label>
            <Select
              id="rule-everything"
              value={shown(everything)}
              onChange={(event) => setValue('everything', event.target.value as AccessLevel)}
            >
              {levels}
            </Select>
            <p className={hintClass}>For example, choose View here and No access for the groups to keep private.</p>
          </div>
          {exceptions(
            'groups',
            'Exceptions for groups',
            'Applies to every server in the group. A restriction wins if a server is also in another group.',
            groups,
            groupGrants,
            () => everything,
          )}
          {exceptions(
            'servers',
            'Exceptions for single servers',
            'Takes precedence over the groups of the server.',
            servers,
            serverGrants,
            (server) => levelFromGroups(everything, groupGrants, server.group_ids),
          )}
          {errors.everything && <p role="alert" className="text-xs text-red-600 dark:text-red-400">{errors.everything.message}</p>}
        </>
      )}

      {error && <p role="alert" className="text-sm text-red-600 dark:text-red-400">{error}</p>}
      <div className="flex gap-2">
        <Button type="submit" size="sm" loading={isSubmitting}>Save rule</Button>
        <Button type="button" size="sm" variant="ghost" onClick={onClose}>Cancel</Button>
      </div>
    </form>
  )
}
