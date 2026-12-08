import { useRef, useEffect, useState } from 'react'
import {
  ArrowLeft,
  Archive,
  Check,
  Columns,
  Download,
  Edit3,
  Eye,
  Flame,
  Pin,
  Plus,
  Share2,
  Tag as TagIcon,
  Trash2,
} from 'lucide-react'
import clsx from 'clsx'
import type { Note, Tag } from '@/types/api'

export type SaveStatus = 'saved' | 'saving' | 'error'
export type ViewMode = 'edit' | 'split' | 'preview'

interface EditorToolbarProps {
  note: Note
  tags: Tag[]
  savedStatus: SaveStatus
  viewMode: ViewMode
  isGeneratingAI: boolean
  onBack: () => void
  onViewModeChange: (mode: ViewMode) => void
  onGenerateAI: () => void
  onExport: () => void
  onToggleTag: (tagId: string) => void
  onCreateTag: (name: string) => Promise<void>
  onTogglePin: () => void
  onToggleShare: () => void
  onArchive: () => void
  onDelete: () => void
}

export default function EditorToolbar({
  note,
  tags,
  savedStatus,
  viewMode,
  isGeneratingAI,
  onBack,
  onViewModeChange,
  onGenerateAI,
  onExport,
  onToggleTag,
  onCreateTag,
  onTogglePin,
  onToggleShare,
  onArchive,
  onDelete,
}: EditorToolbarProps) {
  const [tagMenuOpen, setTagMenuOpen] = useState(false)
  const [newTagName, setNewTagName] = useState('')
  const tagMenuRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (tagMenuRef.current && !tagMenuRef.current.contains(e.target as Node)) {
        setTagMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [])

  const submitNewTag = async () => {
    const trimmed = newTagName.trim()
    if (!trimmed) return
    await onCreateTag(trimmed)
    setNewTagName('')
  }

  return (
    <header className="sticky top-0 z-20 glass border-b border-obsidian-750 px-3 sm:px-6 py-2.5 flex items-center gap-2 sm:gap-3 [html:not(.dark)_&]:border-[#D8CECA]">
      <button onClick={onBack} className="btn-ghost btn-icon text-ash-400" aria-label="Back to notes">
        <ArrowLeft size={16} />
      </button>

      {/* Save status indicator */}
      <div
        role="status"
        aria-live="polite"
        className="flex items-center gap-1.5 px-2.5 py-1 rounded bg-obsidian-950 border border-obsidian-750 [html:not(.dark)_&]:bg-white [html:not(.dark)_&]:border-[#D8CECA]"
      >
        <span
          className={clsx(
            'w-2 h-2 rounded-full transition-all duration-300',
            savedStatus === 'saved' && 'bg-ember-amber shadow-[0_0_8px_rgba(255,138,0,0.6)]',
            savedStatus === 'saving' && 'bg-magma animate-ping',
            savedStatus === 'error' && 'bg-red-500'
          )}
        />
        <span className="text-[11px] font-mono tracking-wider uppercase text-ash-400 [html:not(.dark)_&]:text-[#52463F]">
          {savedStatus === 'saved' && `Saved v${note.version}`}
          {savedStatus === 'saving' && 'Saving…'}
          {savedStatus === 'error' && 'Save failed'}
        </span>
      </div>

      {/* Mode Toggles */}
      <div
        role="group"
        aria-label="Editor view mode"
        className="hidden md:flex items-center rounded bg-obsidian-900 border border-obsidian-750 p-0.5 text-xs font-mono"
      >
        {(['edit', 'split', 'preview'] as const).map((mode) => (
          <button
            key={mode}
            type="button"
            onClick={() => onViewModeChange(mode)}
            aria-pressed={viewMode === mode}
            className={clsx(
              'px-2.5 py-1 rounded flex items-center gap-1 transition-colors capitalize',
              viewMode === mode ? 'bg-obsidian-750 text-ash-100 font-semibold' : 'text-ash-500 hover:text-ash-200'
            )}
          >
            {mode === 'edit' && <Edit3 size={12} />}
            {mode === 'split' && <Columns size={12} />}
            {mode === 'preview' && <Eye size={12} />}
            {mode}
          </button>
        ))}
      </div>

      <div className="flex-1" />

      {/* Action Controls */}
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          onClick={onGenerateAI}
          disabled={isGeneratingAI}
          className={clsx(
            'btn-primary btn-sm gap-1.5 font-mono text-xs tracking-wider shadow-magma-sm',
            isGeneratingAI && 'animate-magma-pulse'
          )}
          id="ai-insights-btn"
        >
          <Flame size={13} className="text-white fill-white/40" />
          <span className="hidden sm:inline">{isGeneratingAI ? 'ANALYZING…' : 'AI INSIGHTS'}</span>
        </button>

        <button
          type="button"
          onClick={onExport}
          className="btn-secondary btn-icon h-8 w-8"
          aria-label="Export as Markdown"
          title="Export as Markdown (.md)"
        >
          <Download size={14} className="text-ash-400" />
        </button>

        <div className="relative" ref={tagMenuRef}>
          <button
            type="button"
            onClick={() => setTagMenuOpen((p) => !p)}
            className="btn-secondary btn-icon h-8 w-8"
            aria-label="Manage tags"
            aria-expanded={tagMenuOpen}
            title="Manage Tags"
          >
            <TagIcon size={14} className="text-ash-400" />
          </button>
          {tagMenuOpen && (
            <div className="absolute right-0 top-10 w-64 card glass rounded-md py-2.5 z-30 animate-slide-up shadow-2xl border-obsidian-650">
              <p className="px-3 py-1 text-[10px] font-mono font-semibold text-ash-500 uppercase tracking-widest">
                Tags
              </p>
              <div className="max-h-48 overflow-y-auto px-1">
                {tags.map((tag) => {
                  const active = note.tags.some((t) => t.id === tag.id)
                  return (
                    <button
                      type="button"
                      key={tag.id}
                      onClick={() => onToggleTag(tag.id)}
                      className="flex items-center gap-2 w-full px-2.5 py-1.5 rounded text-xs font-mono hover:bg-obsidian-750 transition-colors text-left"
                    >
                      <span className="w-2 h-2 rounded-full shrink-0" style={{ background: tag.color || '#6366f1' }} />
                      <span className={clsx('flex-1 truncate', active ? 'text-ash-100 font-semibold' : 'text-ash-400')}>
                        {tag.name}
                      </span>
                      {active && <Check size={12} className="text-magma" />}
                    </button>
                  )
                })}
              </div>
              <div className="mx-3 my-2 h-px bg-obsidian-750 [html:not(.dark)_&]:bg-[#D8CECA]" />
              <div className="flex items-center gap-1.5 px-3">
                <input
                  value={newTagName}
                  onChange={(e) => setNewTagName(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && void submitNewTag()}
                  placeholder="New tag…"
                  aria-label="New tag name"
                  className="input py-1 text-xs font-mono flex-1"
                />
                <button
                  type="button"
                  onClick={() => void submitNewTag()}
                  aria-label="Add tag"
                  className="btn-primary btn-icon shrink-0 h-7 w-7"
                >
                  <Plus size={13} />
                </button>
              </div>
            </div>
          )}
        </div>

        <button
          type="button"
          onClick={onTogglePin}
          aria-label={note.is_pinned ? 'Unpin note' : 'Pin note'}
          className={clsx(
            'btn-secondary btn-icon h-8 w-8 transition-colors',
            note.is_pinned ? 'text-ember-gold border-ember-gold/40 bg-ember-gold/15 hover:bg-ember-gold/25' : 'text-ash-400'
          )}
          title={note.is_pinned ? 'Unpin Note' : 'Pin Note'}
        >
          <Pin size={14} className={note.is_pinned ? 'fill-ember-gold' : ''} />
        </button>

        <button
          type="button"
          onClick={onToggleShare}
          aria-label="Toggle public share link"
          className="btn-secondary btn-icon h-8 w-8"
          title="Share Public Link"
        >
          <Share2 size={14} className={note.is_public ? 'text-emerald-400' : 'text-ash-400'} />
        </button>
        <button
          type="button"
          onClick={onArchive}
          aria-label={note.is_archived ? 'Restore note' : 'Archive note'}
          className="btn-secondary btn-icon h-8 w-8"
          title={note.is_archived ? 'Restore Note' : 'Archive Note'}
        >
          <Archive size={14} className="text-ash-400" />
        </button>
        <button
          type="button"
          onClick={onDelete}
          aria-label="Delete note"
          className="btn-secondary btn-icon h-8 w-8 text-red-400 hover:bg-magma-crimson/15"
          title="Delete Note"
        >
          <Trash2 size={14} />
        </button>
      </div>
    </header>
  )
}
