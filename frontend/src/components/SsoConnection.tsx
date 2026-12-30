import { useEffect, useState } from 'react'
import { zodResolver } from '@hookform/resolvers/zod'
import { useForm, useWatch } from 'react-hook-form'
import { z } from 'zod'
import { AlertTriangle, Check, CheckCircle, Copy, XCircle } from 'lucide-react'
import { SettingToggle } from '@/components/SettingToggle'
import { Button } from '@/components/ui/button'
import { Card, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { ssoApi, type SsoCheckResult, type SsoField, type SsoSettings, type SsoSettingsUpdate } from '@/lib/api'

const hintClass = 'text-xs text-zinc-500 dark:text-zinc-400'

const schema = z.object({
  enabled: z.boolean(),
  display_name: z.string().trim().min(1, 'Enter a name for the button').max(64),
  issuer_url: z.string().trim(),
  client_id: z.string().trim(),
  client_secret: z.string(),
  scopes: z.string().trim().refine((value) => value.split(/\s+/).includes('openid'), 'Scopes must include openid'),
  groups_claim: z.string().trim().min(1, 'Enter the claim that lists the groups'),
  trust_email: z.boolean(),
})
type Values = z.infer<typeof schema>

const toValues = (settings: SsoSettings): Values => ({
  enabled: settings.enabled,
  display_name: settings.display_name,
  issuer_url: settings.issuer_url,
  client_id: settings.client_id,
  client_secret: '',
  scopes: settings.scopes,
  groups_claim: settings.groups_claim,
  trust_email: settings.trust_email,
})

/** Leave out what the environment sets and what was left empty; the hub refuses both. */
function toUpdate(values: Values, locked: SsoField[]): SsoSettingsUpdate {
  return Object.fromEntries(
    Object.entries(values).filter(([name, value]) => value !== '' && !locked.includes(name as SsoField)),
  )
}

const checkIcons = {
  ok: <CheckCircle size={14} className="mt-0.5 shrink-0 text-emerald-600 dark:text-emerald-400" aria-label="OK" />,
  warning: <AlertTriangle size={14} className="mt-0.5 shrink-0 text-amber-600 dark:text-amber-400" aria-label="Warning" />,
  error: <XCircle size={14} className="mt-0.5 shrink-0 text-red-600 dark:text-red-400" aria-label="Problem" />,
}

export function SsoConnection() {
  const [settings, setSettings] = useState<SsoSettings | null>(null)
  const [results, setResults] = useState<SsoCheckResult[] | null>(null)
  const [saved, setSaved] = useState(false)
  const [copied, setCopied] = useState(false)
  const [busy, setBusy] = useState<'save' | 'check' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const { register, handleSubmit, control, reset, setValue, formState: { errors } } = useForm<Values>({
    resolver: zodResolver(schema),
  })
  const [enabled, trustEmail] = useWatch({ control, name: ['enabled', 'trust_email'] })

  useEffect(() => {
    ssoApi
      .get()
      .then(({ data }) => {
        setSettings(data)
        reset(toValues(data))
      })
      .catch((e) => setError(e instanceof Error ? e.message : 'Failed to load the single sign-on settings'))
  }, [reset])

  const save = (action: 'save' | 'check') =>
    handleSubmit(async (values) => {
      if (!settings) return
      setBusy(action)
      setError(null)
      setSaved(false)
      setResults(null)
      try {
        const { data } = await ssoApi.update(toUpdate(values, settings.locked))
        setSettings(data)
        reset(toValues(data))
        setSaved(true)
        if (action === 'check') setResults((await ssoApi.check()).data)
      } catch (e) {
        setError(e instanceof Error ? e.message : 'Failed to save the single sign-on settings')
      } finally {
        setBusy(null)
      }
    })

  const copy = async (text: string) => {
    await navigator.clipboard.writeText(text)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  if (!settings) {
    return error ? <p role="alert" className="text-sm text-red-600 dark:text-red-400">{error}</p> : null
  }

  const locked = (name: SsoField) => settings.locked.includes(name)
  const text = (name: 'display_name' | 'issuer_url' | 'client_id' | 'scopes' | 'groups_claim', label: string, hint: string, placeholder = '') => (
    <div className="space-y-1.5">
      <label htmlFor={`sso-${name}`} className="block text-sm font-medium text-zinc-800 dark:text-zinc-200">{label}</label>
      <Input
        id={`sso-${name}`}
        placeholder={placeholder}
        readOnly={locked(name as SsoField)}
        className={locked(name as SsoField) ? 'opacity-60' : undefined}
        {...register(name)}
      />
      <p className={hintClass}>{locked(name as SsoField) ? 'Set by the environment.' : hint}</p>
      {errors[name] && <p role="alert" className="text-xs text-red-600 dark:text-red-400">{errors[name]?.message}</p>}
    </div>
  )

  return (
    <Card>
      <CardHeader>
        <CardTitle>Single sign-on</CardTitle>
      </CardHeader>
      <form onSubmit={save('save')} className="max-w-2xl space-y-4">
        {settings.problem && (
          <p role="alert" className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-800 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-200">
            {settings.problem}
          </p>
        )}
        {locked('enabled') ? (
          <p className="rounded-lg border border-zinc-200 p-3 text-sm text-zinc-700 dark:border-zinc-800 dark:text-zinc-300">
            Single sign-on is the only way in, because <code>SSO_ONLY</code> is set. The admin password is turned off.
          </p>
        ) : (
          <SettingToggle
            label="Sign in with single sign-on"
            description="Adds a button to the login page. The admin password keeps working unless SSO_ONLY=true is set when the hub starts."
            checked={enabled ?? false}
            onChange={(value) => setValue('enabled', value)}
          />
        )}

        <div className="space-y-1.5">
          <span className="block text-sm font-medium text-zinc-800 dark:text-zinc-200">Redirect address</span>
          <div className="flex items-center gap-2 rounded-md border border-zinc-200 bg-zinc-50 px-3 py-2 dark:border-zinc-800 dark:bg-zinc-950">
            <code className="flex-1 break-all font-mono text-xs text-blue-600 dark:text-blue-300">{settings.redirect_uri}</code>
            <button
              type="button"
              onClick={() => copy(settings.redirect_uri)}
              aria-label="Copy redirect address"
              className="shrink-0 p-1 text-zinc-400 transition-colors hover:text-zinc-700 dark:hover:text-zinc-200"
            >
              {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
            </button>
          </div>
          <p className={hintClass}>Enter this as a strict redirect URI in the provider. It follows SERVICE_URL.</p>
        </div>

        {text('issuer_url', 'Issuer address', 'In Authentik: the "OpenID Configuration Issuer" of the provider.', 'https://auth.example.com/application/o/mcp-central/')}
        {text('client_id', 'Client ID', 'Copy it from the provider.')}

        <div className="space-y-1.5">
          <label htmlFor="sso-client_secret" className="block text-sm font-medium text-zinc-800 dark:text-zinc-200">Client secret</label>
          <Input
            id="sso-client_secret"
            type="password"
            autoComplete="new-password"
            readOnly={locked('client_secret')}
            className={locked('client_secret') ? 'opacity-60' : undefined}
            placeholder={settings.client_secret_set ? 'Saved. Enter a new secret to replace it.' : ''}
            {...register('client_secret')}
          />
          <p className={hintClass}>{locked('client_secret') ? 'Set by the environment.' : 'Stored encrypted.'}</p>
        </div>

        {text('display_name', 'Name on the login button', 'People see "Sign in with" followed by this name.')}

        <details className="rounded-lg border border-zinc-200 p-3 dark:border-zinc-800">
          <summary className="cursor-pointer text-sm font-medium text-zinc-800 dark:text-zinc-200">Advanced</summary>
          <div className="mt-3 space-y-4">
            {text('scopes', 'Scopes', 'Authentik sends groups with the profile scope.')}
            {text('groups_claim', 'Groups claim', 'The field in which the provider lists the groups of a person.')}
            <SettingToggle
              label="Trust unverified email addresses"
              description="Authentik marks every address as unverified by default, so email rules need this. Only turn it on if people cannot change their own address in the provider; otherwise someone could take over another person's access."
              checked={trustEmail ?? false}
              onChange={(value) => setValue('trust_email', value)}
            />
          </div>
        </details>

        {error && <p role="alert" className="text-sm text-red-600 dark:text-red-400">{error}</p>}
        <div className="flex items-center gap-3">
          <Button type="submit" size="sm" loading={busy === 'save'} disabled={busy !== null}>Save</Button>
          <Button type="button" variant="secondary" size="sm" loading={busy === 'check'} disabled={busy !== null} onClick={save('check')}>
            Save and check
          </Button>
          {saved && busy === null && <span role="status" className="text-sm text-zinc-500">Saved.</span>}
        </div>

        {results && (
          <ul aria-label="Check results" className="space-y-2">
            {results.map((result) => (
              <li key={result.name} className="flex gap-2 text-sm">
                {checkIcons[result.status]}
                <span className="min-w-0">
                  <span className="font-medium text-zinc-800 dark:text-zinc-200">{result.name}</span>
                  <span className="block break-words text-xs text-zinc-500 dark:text-zinc-400">{result.detail}</span>
                </span>
              </li>
            ))}
          </ul>
        )}
      </form>
    </Card>
  )
}
