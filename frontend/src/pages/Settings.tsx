import { useEffect, useState } from 'react'
import { gitSyncApi, type GitSyncSettings } from '@/lib/api'
import { SettingToggle } from '@/components/SettingToggle'
import { SsoConnection } from '@/components/SsoConnection'
import { SsoRules } from '@/components/SsoRules'
import { SsoUsers } from '@/components/SsoUsers'
import { Button } from '@/components/ui/button'
import { Card, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'

const labelClass = 'block text-sm font-medium text-zinc-800 dark:text-zinc-200'
const hintClass = 'text-xs text-zinc-500 dark:text-zinc-400'

export default function Settings() {
  const [ruleChanges, setRuleChanges] = useState(0)
  const [settings, setSettings] = useState<GitSyncSettings | null>(null)
  const [token, setToken] = useState('')
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    gitSyncApi
      .get()
      .then((response) => setSettings(response.data))
      .catch((e) => setError(e instanceof Error ? e.message : 'Failed to load settings'))
  }, [])

  const change = (patch: Partial<GitSyncSettings>) => {
    setMessage(null)
    setSettings((current) => current && { ...current, ...patch })
  }

  const save = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!settings) return
    setError(null)
    setMessage(null)
    setSaving(true)
    try {
      const response = await gitSyncApi.update({
        enabled: settings.enabled,
        enabled_for_new_servers: settings.enabled_for_new_servers,
        detect_repository: settings.detect_repository,
        interval_minutes: settings.interval_minutes,
        repositories_url: settings.repositories_url,
        branch: settings.branch,
        ...(token ? { token } : {}),
      })
      setSettings(response.data)
      setToken('')
      setMessage('Saved.')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to save settings')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-bold text-zinc-900 dark:text-zinc-100">Settings</h1>
        <p className="mt-0.5 text-sm text-zinc-500 dark:text-zinc-400">
          Options that apply to the whole hub
        </p>
      </div>

      {error && <p role="alert" className="text-sm text-red-600 dark:text-red-400">{error}</p>}

      {settings && (
        <Card>
          <CardHeader>
            <CardTitle>Updates from Git</CardTitle>
          </CardHeader>
          <form onSubmit={save} className="max-w-2xl space-y-4">
            <SettingToggle
              label="Check for updates"
              description="Turn off to pause updates for every server. Each server keeps its own setting."
              checked={settings.enabled}
              onChange={(enabled) => change({ enabled })}
            />
            <SettingToggle
              label="Update new servers by default"
              description="New servers start with updates on. Code found in the server's repository replaces the code you uploaded."
              checked={settings.enabled_for_new_servers}
              onChange={(enabled_for_new_servers) => change({ enabled_for_new_servers })}
            />

            <SettingToggle
              label="Detect the repository of uploaded servers"
              description="Read the repository address from the .git folder when the uploaded files include one."
              checked={settings.detect_repository}
              onChange={(detect_repository) => change({ detect_repository })}
            />

            <div className="space-y-1.5">
              <label htmlFor="git-interval" className={labelClass}>Minutes between checks</label>
              <Input
                id="git-interval"
                type="number"
                min={1}
                max={1440}
                required
                value={settings.interval_minutes || ''}
                onChange={(event) => change({ interval_minutes: Number(event.target.value) })}
              />
            </div>

            <div className="space-y-1.5">
              <label htmlFor="git-url" className={labelClass}>Repositories address</label>
              <Input
                id="git-url"
                type="url"
                placeholder="https://git.example.com/owner"
                value={settings.repositories_url}
                onChange={(event) => change({ repositories_url: event.target.value })}
              />
              <p className={hintClass}>
                Forgejo address including the owner. A server uses the repository with its own name here, unless you give it a different address.
              </p>
            </div>

            <div className="space-y-1.5">
              <label htmlFor="git-branch" className={labelClass}>Branch</label>
              <Input
                id="git-branch"
                required
                value={settings.branch}
                onChange={(event) => change({ branch: event.target.value })}
              />
            </div>

            <div className="space-y-1.5">
              <label htmlFor="git-token" className={labelClass}>Access token</label>
              <Input
                id="git-token"
                type="password"
                autoComplete="new-password"
                placeholder={settings.token_set ? 'Saved. Enter a new token to replace it.' : ''}
                value={token}
                onChange={(event) => { setMessage(null); setToken(event.target.value) }}
              />
              <p className={hintClass}>Needs read access to the repositories. It is stored encrypted and only sent to the address above.</p>
            </div>

            <div className="flex items-center gap-3">
              <Button type="submit" size="sm" loading={saving}>Save</Button>
              {message && <span role="status" className="text-sm text-zinc-500">{message}</span>}
            </div>
          </form>
        </Card>
      )}

      <SsoConnection />
      <SsoRules onChanged={() => setRuleChanges((count) => count + 1)} />
      {/* Remounted after a rule change, because the roles shown follow from the rules */}
      <SsoUsers key={ruleChanges} />
    </div>
  )
}
