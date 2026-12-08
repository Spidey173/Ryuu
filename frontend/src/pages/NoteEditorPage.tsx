import { useState, useEffect, useRef } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { useNote, useNoteIndexingStatus, useUpdateNote, useDeleteNote, useToggleShare } from '@/hooks/useNotes'
import { useTags, useCreateTag } from '@/hooks/useTags'
import { useNoteAutosave } from '@/hooks/useNoteAutosave'
import { useNoteAI } from '@/hooks/useNoteAI'
import { exportNoteAsMarkdown } from '@/utils/exportNote'
import { FileText } from 'lucide-react'
import MarkdownView from '@/components/shared/MarkdownView'
import ConflictModal from '@/components/notes/ConflictModal'
import EditorToolbar from '@/components/notes/EditorToolbar'
import EditorFormattingBar from '@/components/notes/EditorFormattingBar'
import AICatalystPanel from '@/components/notes/AICatalystPanel'
import { NoteMetaHeader } from '@/components/notes/NoteMetaHeader'
import { MarkdownCodeEditor, MarkdownCodeEditorHandle } from '@/components/notes/MarkdownCodeEditor'
import toast from 'react-hot-toast'

type ViewMode = 'edit' | 'preview' | 'split'

export default function NoteEditorPage() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const { data: note, isLoading, isError } = useNote(id)
  const { data: indexingJob } = useNoteIndexingStatus(id)
  const { data: tags = [] } = useTags()
  const updateNote = useUpdateNote()
  const deleteNote = useDeleteNote()
  const toggleShare = useToggleShare()
  const createTag = useCreateTag()

  const [viewMode, setViewMode] = useState<ViewMode>('edit')
  const titleInputRef = useRef<HTMLInputElement>(null)
  const editorRef = useRef<MarkdownCodeEditorHandle>(null)
  const autosave = useNoteAutosave(id, note, titleInputRef)
  const aiState = useNoteAI(id, autosave.content)

  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 's') {
        e.preventDefault()
        void autosave.saveNow()
      }
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [autosave])

  const handleToggleTask = (lineIndex: number, newChecked: boolean) => {
    const lines = autosave.content.split('\n')
    if (lines[lineIndex] !== undefined) {
      lines[lineIndex] = lines[lineIndex].replace(/^([-*]\s+\[)([ xX])(\]\s+.*)$/, `$1${newChecked ? 'x' : ' '}$3`)
      autosave.updateContent(lines.join('\n'), true)
    }
  }

  const handleCreateTag = async (name: string) => {
    const colors = ['#FF3815', '#FF8A00', '#FFB300', '#E01E00', '#FF5722', '#27C974', '#3B82F6']
    const color = colors[Math.floor(Math.random() * colors.length)]
    try {
      const tag = await createTag.mutateAsync({ name, color })
      const currentTagIds = (note?.tags || []).map((t) => t.id)
      if (id && !currentTagIds.includes(tag.id)) {
        updateNote.mutate({ id, data: { tag_ids: [...currentTagIds, tag.id] } })
      }
    } catch {
      toast.error('Failed to link tag')
    }
  }

  if (isLoading) {
    return (
      <div className="h-full flex flex-col max-w-4xl mx-auto px-6 py-8 gap-4">
        <div className="h-10 w-2/3 rounded bg-obsidian-850 animate-pulse border border-obsidian-750" />
        <div className="h-64 rounded bg-obsidian-850 animate-pulse border border-obsidian-750" />
      </div>
    )
  }

  if (isError || !note) {
    return (
      <div className="flex items-center justify-center h-full">
        <div className="text-center p-8 card max-w-sm mx-auto">
          <FileText size={22} className="mx-auto mb-3 text-magma" />
          <p className="text-ash-300 font-mono text-sm">Note not found</p>
          <button onClick={() => navigate('/notes')} className="btn-secondary mt-4 text-xs font-mono">Return to Notes</button>
        </div>
      </div>
    )
  }

  const ai = aiState.aiResult || note.ai_generation
  const wordCount = (autosave.content || '').split(/\s+/).filter(Boolean).length

  return (
    <div className="h-full flex flex-col max-w-5xl mx-auto px-2 sm:px-4">
      <EditorToolbar
        note={note}
        tags={tags}
        savedStatus={autosave.savedStatus}
        viewMode={viewMode}
        isGeneratingAI={aiState.isGenerating}
        onBack={() => navigate('/notes')}
        onViewModeChange={setViewMode}
        onGenerateAI={() => void aiState.handleGenerateAI('insights', false)}
        onExport={() => {
          exportNoteAsMarkdown(autosave.title, autosave.content)
          toast.success('Markdown file exported!')
        }}
        onToggleTag={(tagId) => {
          if (!id) return
          const currentTagIds = note.tags.map((t) => t.id)
          const next = currentTagIds.includes(tagId) ? currentTagIds.filter((i) => i !== tagId) : [...currentTagIds, tagId]
          updateNote.mutate({ id, data: { tag_ids: next } })
        }}
        onCreateTag={handleCreateTag}
        onTogglePin={() => {
          updateNote.mutate({ id: note.id, data: { is_pinned: !note.is_pinned } })
          toast.success(note.is_pinned ? 'Note unpinned' : 'Note pinned to top')
        }}
        onToggleShare={() => toggleShare.mutate(note.id)}
        onArchive={() => {
          updateNote.mutate({ id: note.id, data: { is_archived: !note.is_archived } })
          toast.success(note.is_archived ? 'Note restored' : 'Note archived')
        }}
        onDelete={async () => {
          if (!confirm('Permanently delete this note?')) return
          await deleteNote.mutateAsync(note.id)
          navigate('/notes')
        }}
      />
      <NoteMetaHeader note={note} />
      <div className="flex-1 overflow-y-auto px-3 sm:px-6 py-4 flex flex-col gap-3">
        <input
          ref={titleInputRef}
          value={autosave.title}
          onChange={(e) => autosave.updateTitle(e.target.value)}
          placeholder="Untitled Note"
          aria-label="Note title"
          className="w-full bg-transparent text-2xl sm:text-3xl font-display font-bold text-ash-100 placeholder-ash-700 outline-none leading-tight tracking-tight [html:not(.dark)_&]:text-[#1E1916]"
          id="note-title-input"
        />
        <EditorFormattingBar
          updatedAt={note.updated_at}
          wordCount={wordCount}
          viewMode={viewMode}
          indexingJob={indexingJob ?? null}
          onInsertFormatting={(p, s, d) => editorRef.current?.insertFormatting(p, s, d)}
        />
        {viewMode === 'edit' && (
          <MarkdownCodeEditor ref={editorRef} value={autosave.content} onChange={(val) => autosave.updateContent(val)} onSave={() => void autosave.saveNow()} />
        )}
        {viewMode === 'preview' && (
          <div className="card p-6 min-h-[450px] border-obsidian-750 bg-obsidian-900/50">
            <MarkdownView content={autosave.content} onToggleTask={handleToggleTask} editable={true} />
          </div>
        )}
        {viewMode === 'split' && (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 flex-1 min-h-[450px]">
            <div className="p-3 bg-obsidian-950/60 rounded border border-obsidian-750 overflow-y-auto">
              <MarkdownCodeEditor ref={editorRef} value={autosave.content} onChange={(val) => autosave.updateContent(val)} onSave={() => void autosave.saveNow()} />
            </div>
            <div className="card p-4 min-h-[450px] overflow-y-auto border-obsidian-750 bg-obsidian-900/40">
              <div className="text-[10px] font-mono uppercase tracking-widest text-ash-600 mb-3 border-b border-obsidian-800 pb-1">Live Preview</div>
              <MarkdownView content={autosave.content} onToggleTask={handleToggleTask} editable={true} />
            </div>
          </div>
        )}
      </div>
      <AICatalystPanel
        isOpen={aiState.aiPanelOpen}
        activeMode={aiState.activeAiMode}
        customPrompt={aiState.customPrompt}
        onCustomPromptChange={aiState.setCustomPrompt}
        isGenerating={aiState.isGenerating}
        generateError={aiState.generateError}
        ai={ai}
        isStreaming={aiState.isStreaming}
        streamingContent={aiState.streamingContent}
        onClose={() => aiState.setAiPanelOpen(false)}
        onGenerate={(m, f, p) => void aiState.handleGenerateAI(m, f, p)}
        onStream={(m, p) => void aiState.handleStreamAI(m, p)}
        onCancelStream={aiState.handleCancelStream}
        onClearStream={() => aiState.setStreamingContent('')}
        onAppendText={(addition, msg) => { autosave.updateContent(autosave.content + addition, true); toast.success(msg) }}
        onReplaceContent={(newContent, msg) => { autosave.updateContent(newContent, true); toast.success(msg) }}
        onApplyTitle={(newTitle) => { autosave.updateTitle(newTitle); void autosave.saveNow(); toast.success('Title applied to note!') }}
      />
      <ConflictModal
        isOpen={autosave.conflictModalOpen}
        conflictData={autosave.conflictData}
        localTitle={autosave.title}
        localContent={autosave.content}
        onResolve={autosave.handleConflictResolve}
        onClose={() => autosave.setConflictModalOpen(false)}
      />
    </div>
  )
}
