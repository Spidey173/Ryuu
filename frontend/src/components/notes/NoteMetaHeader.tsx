import { useState } from 'react'
import { Check, Copy, ExternalLink } from 'lucide-react'
import type { Note } from '@/types/api'
import toast from 'react-hot-toast'

interface NoteMetaHeaderProps {
  note: Note
}

export function NoteMetaHeader({ note }: NoteMetaHeaderProps) {
  const [copiedShare, setCopiedShare] = useState(false)
  const shareUrl = `${window.location.origin}/share/${note.share_token}`

  return (
    <>
      {note.is_public && note.share_token && (
        <div className="mx-2 sm:mx-6 mt-3 flex items-center gap-3 px-4 py-2 rounded-md bg-obsidian-900 border border-emerald-500/30 shadow-magma-sm animate-slide-up">
          <ExternalLink size={14} className="text-emerald-400 shrink-0" />
          <span className="text-xs text-ash-300 flex-1 truncate font-mono">{shareUrl}</span>
          <button
            onClick={() => {
              navigator.clipboard.writeText(shareUrl)
              setCopiedShare(true)
              toast.success('Public link copied!')
              setTimeout(() => setCopiedShare(false), 2000)
            }}
            className="btn-sm bg-emerald-500/15 text-emerald-400 hover:bg-emerald-500/25 border border-emerald-500/30 rounded font-mono text-[11px] gap-1.5 shrink-0"
          >
            {copiedShare ? <Check size={12} /> : <Copy size={12} />}
            {copiedShare ? 'COPIED' : 'COPY LINK'}
          </button>
        </div>
      )}

      {note.tags.length > 0 && (
        <div className="flex items-center gap-2 px-3 sm:px-6 mt-3 flex-wrap">
          {note.tags.map((tag) => (
            <span
              key={tag.id}
              className="badge text-[10px] font-mono py-0.5 px-2"
              style={{
                background: `${tag.color || '#FF3815'}18`,
                color: tag.color || '#FF5722',
                border: `1px solid ${tag.color || '#FF3815'}40`,
              }}
            >
              #{tag.name}
            </span>
          ))}
        </div>
      )}
    </>
  )
}
