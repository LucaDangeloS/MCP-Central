import type { Group } from '@/lib/api'
import { groupColors } from '@/lib/groupColors'
import { cn } from '@/lib/utils'

export function GroupChip({ group }: { group: Group }) {
  const color = groupColors[group.color]
  return (
    <span className={cn('inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium', color.chip)}>
      <span className={cn('h-2 w-2 rounded-full', color.dot)} aria-hidden="true" />
      {group.name}
    </span>
  )
}
