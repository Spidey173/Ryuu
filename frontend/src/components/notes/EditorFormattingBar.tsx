import { Bold, CheckSquare, Clock, Code, Heading, Italic, Quote } from 'lucide-react'
import { formatDistanceToNow } from 'date-fns'
import type { IndexingJob } from '@/types/api'
import type { ViewMode } from './EditorToolbar'

interface EditorFormattingBarProps {
  updatedAt?: string
  wordCount: number
  viewMode: ViewMode
  indexingJob?: IndexingJob | null
  onInsertFormatting: (prefix: string, suffix?: string, defaultText?: string) => void
}

function formatTimeAgo(dateStr?: string): string {
  if (!dateStr) return 'Just now'
  try {
    const d = new Date(dateStr)
    return Number.isNaN(d.getTime()) ? 'Just now' : formatDistanceToNow(d, { addSuffix: true })
  } catch {
    return 'Just now'
  }
}

export default function EditorFormattingBar({
  updatedAt,
  wordCount,
  viewMode,
  indexingJob,
  onInsertFormatting,
}: EditorFormattingBarProps) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono text-ash-500 border-b border-obsidian-800 pb-2.5 [html:not(.dark)_&]:border-[#D8CECA]">
      <div className="flex items-center gap-2 flex-wrap">
        <span className="flex items-center gap-1">
          <Clock size={11} />
          {updatedAt ? `Updated ${formatTimeAgo(updatedAt)}` : 'Draft'}
        </span>
        <span>·</span>
        <span>{wordCount} words</span>
        {indexingJob && (
          <>
            <span>·</span>
            <span
              className="px-1.5 py-0.5 rounded text-[10px] border border-obsidian-750 bg-obsidian-900"
              title={`Embedding index status (${indexingJob.embedding_model})`}
            >
              RAG: {indexingJob.status}
            </span>
          </>
        )}
      </div>

      {viewMode !== 'preview' && (
        <div className="flex items-center gap-1" role="toolbar" aria-label="Markdown formatting">
          <button
            type="button"
            onClick={() => onInsertFormatting('**', '**', 'bold text')}
            className="btn-ghost p-1 h-6 w-6 text-ash-400 hover:text-ash-100"
            aria-label="Bold"
            title="Bold (**text**)"
          >
            <Bold size={12} />
          </button>
          <button
            type="button"
            onClick={() => onInsertFormatting('*', '*', 'italic text')}
            className="btn-ghost p-1 h-6 w-6 text-ash-400 hover:text-ash-100"
            aria-label="Italic"
            title="Italic (*text*)"
          >
            <Italic size={12} />
          </button>
          <button
            type="button"
            onClick={() => onInsertFormatting('## ', '', 'Heading')}
            className="btn-ghost p-1 h-6 w-6 text-ash-400 hover:text-ash-100"
            aria-label="Heading"
            title="Heading (## text)"
          >
            <Heading size={12} />
          </button>
          <button
            type="button"
            onClick={() => onInsertFormatting('- [ ] ', '', 'Task to execute')}
            className="btn-ghost p-1 h-6 w-6 text-ash-400 hover:text-ash-100"
            aria-label="Checklist"
            title="Checklist (- [ ])"
          >
            <CheckSquare size={12} />
          </button>
          <button
            type="button"
            onClick={() => onInsertFormatting('```\n', '\n```', 'code block')}
            className="btn-ghost p-1 h-6 w-6 text-ash-400 hover:text-ash-100"
            aria-label="Code block"
            title="Code block"
          >
            <Code size={12} />
          </button>
          <button
            type="button"
            onClick={() => onInsertFormatting('> ', '', 'quoted thought')}
            className="btn-ghost p-1 h-6 w-6 text-ash-400 hover:text-ash-100"
            aria-label="Blockquote"
            title="Blockquote"
          >
            <Quote size={12} />
          </button>
        </div>
      )}
    </div>
  )
}
