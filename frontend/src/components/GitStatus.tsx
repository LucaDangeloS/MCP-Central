import { GitBranch } from 'lucide-react'
import type { GitSyncSettings, Server } from '@/lib/api'
import { gitStatus, repositoryUrl } from '@/lib/gitStatus'
import { cn, formatDate } from '@/lib/utils'

const toneClasses = {
  ok: 'text-emerald-600 dark:text-emerald-400',
  muted: 'text-zinc-500',
  error: 'text-red-600 dark:text-red-400',
}

/** Compact status for the collapsed server row. */
export function GitSummary({ server, settings }: { server: Server; settings: GitSyncSettings }) {
  if (server.source_type === 'proxy' || !server.git_sync) return null
  const status = gitStatus(server, settings)
  return (
    <span className={cn('inline-flex items-center gap-1', toneClasses[status.tone])}>
      <GitBranch size={12} aria-hidden="true" />
      {server.git_commit && <code className="font-mono">{server.git_commit.slice(0, 7)}</code>}
      {status.text}
    </span>
  )
}

export function GitDetails({ server, settings }: { server: Server; settings: GitSyncSettings }) {
  const status = gitStatus(server, settings)
  const repository = repositoryUrl(server, settings)
  const commitLink = (commit: string) =>
    repository ? (
      <GitLink href={`${repository}/commit/${commit}`}>{commit.slice(0, 7)}</GitLink>
    ) : (
      commit.slice(0, 7)
    )
  return (
    <>
      <Row label="Git updates">
        <span className={toneClasses[status.tone]}>{status.text}</span>
      </Row>
      {repository && (server.git_sync || server.git_url) && (
        <Row label="Repository">
          <GitLink href={repository}>{repository}</GitLink> ({settings.branch})
        </Row>
      )}
      {server.git_commit && (
        <Row label="Installed commit">
          {commitLink(server.git_commit)} {server.git_commit_message}
        </Row>
      )}
      {server.git_latest_commit && server.git_latest_commit !== server.git_commit && (
        <Row label="Latest commit">{commitLink(server.git_latest_commit)}</Row>
      )}
      {server.git_checked_at && <Row label="Last checked">{formatDate(server.git_checked_at)}</Row>}
      {server.git_sync && server.git_error && (
        <Row label="Update problem">
          <span className="block max-h-40 overflow-y-auto whitespace-pre-wrap text-red-600 dark:text-red-400">{server.git_error}</span>
        </Row>
      )}
    </>
  )
}

function GitLink({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="font-mono text-blue-600 hover:underline dark:text-blue-400"
    >
      {children}
    </a>
  )
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-4">
      <span className="w-32 shrink-0 text-zinc-500">{label}</span>
      <span className="min-w-0 break-words text-zinc-800 dark:text-zinc-200">{children}</span>
    </div>
  )
}
