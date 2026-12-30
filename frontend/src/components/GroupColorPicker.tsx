import { useState } from 'react'
import { Check } from 'lucide-react'
import type { Group, GroupColor } from '@/lib/api'
import { groupColorNames, groupColors } from '@/lib/groupColors'
import { cn } from '@/lib/utils'

const focusRing =
  'focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:ring-offset-2 dark:focus-visible:ring-offset-zinc-900'

/** The color of a group. People who may edit the group can click it to pick another one. */
export function GroupColorPicker({ group, onPick }: { group: Group; onPick: (color: GroupColor) => void }) {
  const [open, setOpen] = useState(false)
  const dot = cn('h-4 w-4 shrink-0 rounded-full', groupColors[group.color].dot)

  if (!group.can_edit) return <span className={dot} role="img" aria-label={`Color: ${group.color}`} />

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        aria-label={`Change color of ${group.name}, now ${group.color}`}
        title="Change color"
        className={cn(dot, focusRing, 'cursor-pointer transition-transform hover:scale-125')}
      />
      {open && (
        <span
          role="group"
          aria-label={`Colors for ${group.name}`}
          className="order-last inline-flex flex-wrap items-center gap-1.5 rounded-full border border-zinc-200 bg-zinc-50 px-2 py-1 dark:border-zinc-700 dark:bg-zinc-950"
        >
          {groupColorNames.map((color) => (
            <button
              key={color}
              type="button"
              onClick={() => {
                setOpen(false)
                if (color !== group.color) onPick(color)
              }}
              aria-label={color}
              aria-pressed={color === group.color}
              title={color}
              className={cn(
                'flex h-5 w-5 cursor-pointer items-center justify-center rounded-full text-white transition-transform hover:scale-110',
                focusRing,
                groupColors[color].dot,
              )}
            >
              {color === group.color && <Check size={12} strokeWidth={3} aria-hidden="true" />}
            </button>
          ))}
        </span>
      )}
    </>
  )
}
