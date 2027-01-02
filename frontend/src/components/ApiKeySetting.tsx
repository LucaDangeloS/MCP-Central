import { SettingToggle } from '@/components/SettingToggle'

/** Existing keys turn the requirement on. The setting decides what applies once they are gone. */
export function ApiKeySetting({
  kind,
  keyCount,
  checked,
  onChange,
  requiredByGroup = false,
}: {
  kind: 'group' | 'server'
  keyCount: number
  checked: boolean
  onChange: (checked: boolean) => void
  requiredByGroup?: boolean
}) {
  if (keyCount > 0) {
    return (
      <div className="space-y-2">
        <SettingToggle
          label="Require API key"
          description={`On, because this ${kind} has ${keyCount === 1 ? 'an API key' : `${keyCount} API keys`}.`}
          checked
          disabled
          onChange={onChange}
        />
        <label className="flex items-center gap-2 px-3 text-sm text-zinc-700 dark:text-zinc-300">
          <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />
          Keep it on after the last key is deleted
        </label>
      </div>
    )
  }
  return (
    <SettingToggle
      label="Require API key"
      description={
        requiredByGroup
          ? 'One of its groups already requires an API key, so this server does too.'
          : `Only clients with an API key for this ${kind}${kind === 'server' ? ' or one of its groups' : ''} can find and use it.`
      }
      checked={checked}
      onChange={onChange}
    />
  )
}
