import { describe, expect, it } from 'vitest'
import type { GitSyncSettings, Server } from '@/lib/api'
import { gitStatus } from '@/lib/gitStatus'

const settings = {
  enabled: true,
  repositories_url: 'https://git.example.com/owner',
  token_set: true,
} as GitSyncSettings

const server = {
  git_sync: true,
  git_commit: 'a',
  git_latest_commit: 'a',
  git_checked_at: '2026-12-24T00:00:00Z',
  git_error: null,
  status: 'running',
} as Server

describe('gitStatus', () => {
  it.each([
    ['Up to date', {}, {}],
    ['Updates off', { git_sync: false }, {}],
    ['Updates paused', { git_error: 'x' }, { enabled: false }],
    ['No repository set', {}, { repositories_url: '' }],
    ['Up to date', { git_url: 'https://github.com/o/r' }, { repositories_url: '' }],
    ['Not checked yet', { git_checked_at: null }, {}],
    ['Update problem', { git_error: 'x' }, {}],
    ['Updating', { git_latest_commit: 'b' }, {}],
    ['Update installs after you start the server', { git_latest_commit: 'b', status: 'stopped' }, {}],
  ])('%s', (text, serverPatch, settingsPatch) => {
    const result = gitStatus({ ...server, ...serverPatch } as Server, { ...settings, ...settingsPatch })
    expect(result.text).toBe(text)
  })
})
