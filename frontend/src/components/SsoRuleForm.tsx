import { useState } from 'react'
import { zodResolver } from '@hookform/resolvers/zod'
import { useForm, useWatch } from 'react-hook-form'
import { z } from 'zod'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { ssoApi, type Group, type Server, type SsoGrant, type SsoRule } from '@/lib/api'
import { grantLevel, roleHints, withGrant, type GrantLevel } from '@/lib/ssoRules'

const labelClass = 'block text-sm font-medium text-zinc-800 dark:text-zinc-200'
const grant = z.object({ id: z.number(), can_edit: z.boolean() })
const schema = z
  .object({
    kind: z.enum(['group', 'email']),
    value: z.string().trim().min(1, 'Enter a group name or an email address'),
    role: z.enum(['admin', 'user', 'viewer']),
    everything: z.enum(['none', 'view', 'edit']),
    groups: z.array(grant),
    servers: z.array(grant),
  })
  .refine(
    (rule) => rule.role === 'admin' || rule.everything !== 'none' || rule.groups.length + rule.servers.length > 0,
    { path: ['everything'], message: 'Choose at least one group or MCP server' },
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

  const levels = (
    <>
      <option value="none">No access</option>
      <option value="view">View</option>
      {role === 'user' && <option value="edit">Edit</option>}
    </>
  )
  const shown = (level: GrantLevel) => (role === 'viewer' && level === 'edit' ? 'view' : level)
  const grantList = (field: 'groups' | 'servers', title: string, items: (Group | Server)[], grants: SsoGrant[]) =>
    items.length > 0 && (
      <fieldset className="space-y-2">
        <legend className={labelClass}>{title}</legend>
        <div className="max-h-56 space-y-1.5 overflow-y-auto pr-1">
          {items.map((item) => (
            <div key={item.id} className="flex items-center justify-between gap-3">
              <span className="min-w-0 truncate text-sm text-zinc-700 dark:text-zinc-300">{item.name}</span>
              <div className="w-36 shrink-0">
                <Select
                  value={shown(grantLevel(grants, item.id))}
                  onChange={(event) => setValue(field, withGrant(grants, item.id, event.target.value as GrantLevel))}
                  aria-label={`Access to ${field === 'groups' ? 'group' : 'server'} ${item.name}`}
                  className="py-1.5 text-xs"
                >
                  {levels}
                </Select>
              </div>
            </div>
          ))}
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
        <p className="text-xs text-zinc-500 dark:text-zinc-400">{roleHints[role]}</p>
      </div>

      {role !== 'admin' && (
        <>
          <div className="space-y-1.5">
            <label htmlFor="rule-everything" className={labelClass}>All groups and servers, including future ones</label>
            <Select
              id="rule-everything"
              value={shown(everything)}
              onChange={(event) => setValue('everything', event.target.value as GrantLevel)}
            >
              {levels}
            </Select>
          </div>
          {grantList('groups', 'MCP Central groups, with every server in them', groups, groupGrants)}
          {grantList('servers', 'Single MCP servers', servers, serverGrants)}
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
