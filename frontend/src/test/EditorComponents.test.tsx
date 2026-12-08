import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import EditorToolbar from '@/components/notes/EditorToolbar'
import AICatalystPanel from '@/components/notes/AICatalystPanel'
import type { Note } from '@/types/api'

const sampleNote: Note = {
  id: 'n-1',
  title: 'Architecture Spec',
  content: 'Atomic OCC and pgvector HNSW.',
  version: 3,
  is_pinned: false,
  is_archived: false,
  is_public: false,
  tags: [],
  ai_generation: null,
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-01T10:05:00Z',
}

describe('EditorToolbar', () => {
  it('renders current note version and fires view-mode and AI callbacks', () => {
    const onViewModeChange = vi.fn()
    const onGenerateAI = vi.fn()

    render(
      <EditorToolbar
        note={sampleNote}
        tags={[]}
        savedStatus="saved"
        viewMode="edit"
        isGeneratingAI={false}
        onBack={vi.fn()}
        onViewModeChange={onViewModeChange}
        onGenerateAI={onGenerateAI}
        onExport={vi.fn()}
        onToggleTag={vi.fn()}
        onCreateTag={vi.fn().mockResolvedValue(undefined)}
        onTogglePin={vi.fn()}
        onToggleShare={vi.fn()}
        onArchive={vi.fn()}
        onDelete={vi.fn()}
      />
    )

    expect(screen.getByText('Saved v3')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /preview/i }))
    expect(onViewModeChange).toHaveBeenCalledWith('preview')
    fireEvent.click(screen.getByRole('button', { name: /ai insights/i }))
    expect(onGenerateAI).toHaveBeenCalledTimes(1)
  })
})

describe('AICatalystPanel', () => {
  it('displays error alert and retry action when generation fails', () => {
    const onGenerate = vi.fn()
    render(
      <AICatalystPanel
        isOpen={true}
        activeMode="insights"
        customPrompt=""
        onCustomPromptChange={vi.fn()}
        isGenerating={false}
        generateError="AI provider unavailable"
        ai={null}
        isStreaming={false}
        streamingContent=""
        onClose={vi.fn()}
        onGenerate={onGenerate}
        onStream={vi.fn()}
        onCancelStream={vi.fn()}
        onClearStream={vi.fn()}
        onAppendText={vi.fn()}
        onReplaceContent={vi.fn()}
        onApplyTitle={vi.fn()}
      />
    )

    expect(screen.getByRole('alert')).toHaveTextContent('AI provider unavailable')
    fireEvent.click(screen.getByRole('button', { name: /retry/i }))
    expect(onGenerate).toHaveBeenCalledWith('insights', true)
  })

  it('shows Stop Stream button while streaming and invokes onCancelStream', () => {
    const onCancelStream = vi.fn()
    render(
      <AICatalystPanel
        isOpen={true}
        activeMode="insights"
        customPrompt=""
        onCustomPromptChange={vi.fn()}
        isGenerating={false}
        generateError={null}
        ai={null}
        isStreaming={true}
        streamingContent="Partial streamed token"
        onClose={vi.fn()}
        onGenerate={vi.fn()}
        onStream={vi.fn()}
        onCancelStream={onCancelStream}
        onClearStream={vi.fn()}
        onAppendText={vi.fn()}
        onReplaceContent={vi.fn()}
        onApplyTitle={vi.fn()}
      />
    )

    expect(screen.getByTestId('sse-stream-output')).toHaveTextContent('Partial streamed token')
    fireEvent.click(screen.getByRole('button', { name: /stop stream/i }))
    expect(onCancelStream).toHaveBeenCalledTimes(1)
  })
})
