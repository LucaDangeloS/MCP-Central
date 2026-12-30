import type { GroupColor } from '@/lib/api'

/** Written out in full, because Tailwind only generates class names it finds in the source. */
export const groupColors: Record<GroupColor, { dot: string; chip: string; edge: string }> = {
  blue: {
    dot: 'bg-blue-500',
    chip: 'border-blue-300 bg-blue-50 text-blue-800 dark:border-blue-700 dark:bg-blue-950/60 dark:text-blue-200',
    edge: 'border-l-blue-500 dark:border-l-blue-500',
  },
  orange: {
    dot: 'bg-orange-500',
    chip: 'border-orange-300 bg-orange-50 text-orange-800 dark:border-orange-700 dark:bg-orange-950/60 dark:text-orange-200',
    edge: 'border-l-orange-500 dark:border-l-orange-500',
  },
  green: {
    dot: 'bg-green-500',
    chip: 'border-green-300 bg-green-50 text-green-800 dark:border-green-700 dark:bg-green-950/60 dark:text-green-200',
    edge: 'border-l-green-500 dark:border-l-green-500',
  },
  purple: {
    dot: 'bg-purple-500',
    chip: 'border-purple-300 bg-purple-50 text-purple-800 dark:border-purple-700 dark:bg-purple-950/60 dark:text-purple-200',
    edge: 'border-l-purple-500 dark:border-l-purple-500',
  },
  pink: {
    dot: 'bg-pink-500',
    chip: 'border-pink-300 bg-pink-50 text-pink-800 dark:border-pink-700 dark:bg-pink-950/60 dark:text-pink-200',
    edge: 'border-l-pink-500 dark:border-l-pink-500',
  },
  teal: {
    dot: 'bg-teal-500',
    chip: 'border-teal-300 bg-teal-50 text-teal-800 dark:border-teal-700 dark:bg-teal-950/60 dark:text-teal-200',
    edge: 'border-l-teal-500 dark:border-l-teal-500',
  },
  yellow: {
    dot: 'bg-yellow-500',
    chip: 'border-yellow-300 bg-yellow-50 text-yellow-800 dark:border-yellow-700 dark:bg-yellow-950/60 dark:text-yellow-200',
    edge: 'border-l-yellow-500 dark:border-l-yellow-500',
  },
  red: {
    dot: 'bg-red-500',
    chip: 'border-red-300 bg-red-50 text-red-800 dark:border-red-700 dark:bg-red-950/60 dark:text-red-200',
    edge: 'border-l-red-500 dark:border-l-red-500',
  },
  lime: {
    dot: 'bg-lime-500',
    chip: 'border-lime-300 bg-lime-50 text-lime-800 dark:border-lime-700 dark:bg-lime-950/60 dark:text-lime-200',
    edge: 'border-l-lime-500 dark:border-l-lime-500',
  },
  gray: {
    dot: 'bg-gray-500',
    chip: 'border-gray-300 bg-gray-50 text-gray-800 dark:border-gray-700 dark:bg-gray-950/60 dark:text-gray-200',
    edge: 'border-l-gray-500 dark:border-l-gray-500',
  },
}

export const groupColorNames = Object.keys(groupColors) as GroupColor[]
