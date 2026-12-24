import type { GitSyncSettings, Server } from '@/lib/api'

export interface GitStatus {
  text: string
  tone: 'ok' | 'muted' | 'error'
}

/** The server's own repository, or the one with its name at the hub-wide address. */
export function repositoryUrl(server: Server, settings: GitSyncSettings): string | null {
  if (server.git_url) return server.git_url
  return settings.repositories_url ? `${settings.repositories_url}/${server.name}` : null
}

/** One-line summary of whether a server follows its Git repository. */
export function gitStatus(server: Server, settings: GitSyncSettings): GitStatus {
  if (!server.git_sync) return { text: 'Updates off', tone: 'muted' }
  if (!repositoryUrl(server, settings)) return { text: 'No repository set', tone: 'error' }
  if (!settings.enabled) return { text: 'Updates paused', tone: 'muted' }
  if (server.git_error) return { text: 'Update problem', tone: 'error' }
  if (!server.git_checked_at) return { text: 'Not checked yet', tone: 'muted' }
  if (server.git_commit !== server.git_latest_commit) {
    return server.status === 'stopped'
      ? { text: 'Update installs after you start the server', tone: 'muted' }
      : { text: 'Updating', tone: 'muted' }
  }
  return { text: 'Up to date', tone: 'ok' }
}
