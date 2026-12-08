import {
  CornerDownLeft,
  Flame,
  Layers,
  Loader2,
  Radio,
  RefreshCw,
  Sparkles,
  Square,
  Target,
  Wand2,
  X,
  Zap,
} from 'lucide-react'
import clsx from 'clsx'
import type { AIGeneration, AIMode, AIResponse } from '@/types/api'

interface AICatalystPanelProps {
  isOpen: boolean
  activeMode: AIMode
  customPrompt: string
  onCustomPromptChange: (val: string) => void
  isGenerating: boolean
  generateError: string | null
  ai: AIResponse | AIGeneration | null
  isStreaming: boolean
  streamingContent: string
  onClose: () => void
  onGenerate: (mode: AIMode, force: boolean, prompt?: string) => void
  onStream: (mode: AIMode, prompt?: string) => void
  onCancelStream: () => void
  onClearStream: () => void
  onAppendText: (text: string, toastMessage: string) => void
  onReplaceContent: (newContent: string, toastMessage: string) => void
  onApplyTitle: (newTitle: string) => void
}

export default function AICatalystPanel({
  isOpen,
  activeMode,
  customPrompt,
  onCustomPromptChange,
  isGenerating,
  generateError,
  ai,
  isStreaming,
  streamingContent,
  onClose,
  onGenerate,
  onStream,
  onCancelStream,
  onClearStream,
  onAppendText,
  onReplaceContent,
  onApplyTitle,
}: AICatalystPanelProps) {
  if (!isOpen) return null

  const formattedContent = ai && 'formatted_content' in ai ? ai.formatted_content : null

  return (
    <section
      aria-label="AI Analysis Panel"
      className="border-t border-obsidian-750 bg-obsidian-900/95 backdrop-blur-2xl shadow-2xl animate-slide-up [html:not(.dark)_&]:bg-white/95 [html:not(.dark)_&]:border-[#D8CECA] rounded-t-lg"
    >
      <div className="px-4 sm:px-6 py-4">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-2 mb-3 pb-2 border-b border-obsidian-800 [html:not(.dark)_&]:border-[#E8E1D9]">
          <div className="flex items-center gap-2">
            <div className="w-6 h-6 rounded bg-magma/20 border border-magma/40 flex items-center justify-center">
              <Flame size={14} className="text-magma animate-pulse" />
            </div>
            <span className="text-xs font-display font-bold uppercase tracking-widest text-ash-100 [html:not(.dark)_&]:text-[#1E1916]">
              AI Synthesis Panel
            </span>
          </div>

          {/* Mode Selectors */}
          <div className="flex items-center gap-1.5 font-mono text-xs flex-wrap">
            <button
              type="button"
              onClick={() => onGenerate('insights', true)}
              disabled={isGenerating || isStreaming}
              className={clsx(
                'btn-sm px-2.5 py-1 rounded text-[11px] gap-1',
                activeMode === 'insights' && !isStreaming ? 'bg-magma text-white' : 'btn-secondary'
              )}
            >
              <Zap size={11} /> Synthesis
            </button>
            <button
              type="button"
              onClick={() => onGenerate('format', true)}
              disabled={isGenerating || isStreaming}
              className={clsx(
                'btn-sm px-2.5 py-1 rounded text-[11px] gap-1',
                activeMode === 'format' ? 'bg-magma text-white' : 'btn-secondary'
              )}
            >
              <Wand2 size={11} /> Polish MD
            </button>
            <button
              type="button"
              onClick={() => onGenerate('checklist', true)}
              disabled={isGenerating || isStreaming}
              className={clsx(
                'btn-sm px-2.5 py-1 rounded text-[11px] gap-1',
                activeMode === 'checklist' ? 'bg-magma text-white' : 'btn-secondary'
              )}
            >
              <Layers size={11} /> Tasks
            </button>
            {isStreaming ? (
              <button
                type="button"
                onClick={onCancelStream}
                className="btn-sm px-2.5 py-1 rounded text-[11px] gap-1 bg-red-500/20 text-red-300 border border-red-500/40"
              >
                <Square size={10} /> Stop Stream
              </button>
            ) : (
              <button
                type="button"
                onClick={() => onStream('insights')}
                className="btn-sm px-2.5 py-1 rounded text-[11px] gap-1 btn-secondary text-ember-spark"
              >
                <Radio size={11} /> Stream Live
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              aria-label="Close AI panel"
              className="btn-ghost btn-icon text-ash-500 ml-1"
            >
              <X size={14} />
            </button>
          </div>
        </div>

        {/* Custom Directive Input */}
        <div className="flex items-center gap-2 mb-3.5 px-3 py-1.5 rounded-lg bg-obsidian-950 border border-obsidian-800 focus-within:border-magma/60 transition-all [html:not(.dark)_&]:bg-[#FAF7F4] [html:not(.dark)_&]:border-[#D8CECA]">
          <Sparkles size={13} className="text-magma shrink-0" />
          <input
            value={customPrompt}
            onChange={(e) => onCustomPromptChange(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && customPrompt.trim() && !isGenerating && !isStreaming) {
                onGenerate('custom', true, customPrompt)
              }
            }}
            placeholder="Ask AI anything about this note..."
            aria-label="Custom AI prompt"
            className="bg-transparent text-xs font-mono text-ash-200 placeholder-ash-500 outline-none flex-1 [html:not(.dark)_&]:text-[#1E1916]"
          />
          <button
            type="button"
            onClick={() => customPrompt.trim() && onGenerate('custom', true, customPrompt)}
            disabled={!customPrompt.trim() || isGenerating || isStreaming}
            className="btn-primary btn-sm py-1 px-2.5 text-[10px] font-mono gap-1 disabled:opacity-40"
          >
            <span>RUN</span>
            <CornerDownLeft size={11} />
          </button>
        </div>

        {/* Streaming SSE Box */}
        {(isStreaming || streamingContent) && (
          <div className="mb-4 card p-4 border-amber-500/40 bg-obsidian-950/80 rounded-lg animate-fade-in [html:not(.dark)_&]:bg-white">
            <div className="flex items-center justify-between pb-2 mb-2 border-b border-obsidian-800 text-[10px] font-mono [html:not(.dark)_&]:border-[#E8E1D9]">
              <span className="flex items-center gap-2 text-ember-spark font-bold">
                <span className={clsx('w-2 h-2 rounded-full bg-emerald-400', isStreaming && 'animate-ping')} />
                {isStreaming ? 'STREAMING TOKENS…' : 'STREAM COMPLETE'}
              </span>
              <div className="flex items-center gap-2">
                {streamingContent && !isStreaming && (
                  <button
                    type="button"
                    onClick={() =>
                      onAppendText(`\n\n### AI Live Stream Synthesis\n${streamingContent}\n`, 'Appended stream to note!')
                    }
                    className="btn-primary btn-sm text-[10px] font-mono py-0.5 px-2"
                  >
                    + Append to Note
                  </button>
                )}
                <button
                  type="button"
                  onClick={onClearStream}
                  aria-label="Clear stream output"
                  className="btn-ghost btn-icon p-0.5 text-ash-500 hover:text-ash-100"
                >
                  <X size={12} />
                </button>
              </div>
            </div>
            <div
              data-testid="sse-stream-output"
              className="font-mono text-xs text-ash-200 whitespace-pre-wrap leading-relaxed max-h-60 overflow-y-auto [html:not(.dark)_&]:text-[#2B2420]"
            >
              {streamingContent}
              {isStreaming && <span className="inline-block w-1.5 h-3.5 bg-magma ml-1 animate-pulse" />}
            </div>
          </div>
        )}

        {/* Loading / Error / Result States */}
        {isGenerating ? (
          <div className="space-y-3 py-4 animate-magma-pulse font-mono text-xs" role="status">
            <div className="flex items-center gap-2 text-magma">
              <Loader2 size={15} className="animate-spin" />
              <span>Running AI synthesis…</span>
            </div>
            <div className="h-14 rounded bg-obsidian-800 animate-pulse border border-obsidian-750" />
          </div>
        ) : generateError ? (
          <div
            role="alert"
            className="text-center py-5 card border-magma-crimson/30 bg-magma-crimson/10 font-mono text-xs"
          >
            <p className="text-magma-blaze">{generateError}</p>
            <button
              type="button"
              onClick={() => onGenerate(activeMode, true)}
              className="btn-primary btn-sm mt-3 gap-1.5"
            >
              <RefreshCw size={12} /> Retry
            </button>
          </div>
        ) : ai ? (
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3 animate-fade-in text-xs">
            <div className="card p-3.5 col-span-1 md:col-span-2 border-obsidian-750">
              <div className="flex items-center justify-between mb-2">
                <div className="flex items-center gap-1.5 font-mono text-[10px] font-bold text-ash-400 uppercase tracking-widest">
                  <Zap size={12} className="text-magma" />
                  <span>{activeMode === 'custom' ? 'AI RESPONSE' : 'SUMMARY'}</span>
                </div>
                {activeMode === 'custom' && ai.summary && (
                  <button
                    type="button"
                    onClick={() =>
                      onAppendText(
                        `\n\n### AI Directive: ${customPrompt || 'Custom Inquiry'}\n${ai.summary}\n`,
                        'Appended AI response to note!'
                      )
                    }
                    className="text-[10px] font-mono text-magma-blaze hover:underline"
                  >
                    + Append to Note
                  </button>
                )}
              </div>
              <p className="text-ash-200 leading-relaxed font-sans">{ai.summary}</p>

              {formattedContent && (
                <div className="mt-3 pt-3 border-t border-obsidian-800 flex items-center justify-between">
                  <span className="text-[11px] font-mono text-emerald-400">Formatted Markdown Ready</span>
                  <button
                    type="button"
                    onClick={() => onReplaceContent(formattedContent, 'Formatted Markdown applied to note!')}
                    className="btn-primary btn-sm text-[11px] font-mono py-1 px-3"
                  >
                    Apply to Note
                  </button>
                </div>
              )}
            </div>

            <div className="card p-3.5 border-obsidian-750 flex flex-col justify-between">
              <div>
                <div className="flex items-center gap-1.5 mb-2 font-mono text-[10px] font-bold text-ash-400 uppercase tracking-widest">
                  <Target size={12} className="text-ember-amber" />
                  <span>SUGGESTED TITLE</span>
                </div>
                <p className="font-display font-semibold text-ash-100 leading-snug">{ai.suggested_title}</p>
              </div>
              {ai.suggested_title && (
                <button
                  type="button"
                  onClick={() => onApplyTitle(ai.suggested_title!)}
                  className="btn-secondary btn-sm mt-3 w-full font-mono text-[10px] text-magma-blaze hover:text-white hover:bg-magma border-magma/30"
                >
                  Apply Title
                </button>
              )}
            </div>

            {ai.action_items && ai.action_items.length > 0 && (
              <div className="card p-3.5 col-span-1 md:col-span-3 border-obsidian-750">
                <div className="flex items-center justify-between mb-2">
                  <div className="flex items-center gap-1.5 font-mono text-[10px] font-bold text-ash-400 uppercase tracking-widest">
                    <Layers size={12} className="text-ember-gold" />
                    <span>ACTION ITEMS ({ai.action_items.length})</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      const checklistText =
                        '\n\n### Action Items\n' + ai.action_items!.map((it) => `- [ ] ${it}`).join('\n')
                      onAppendText(checklistText, 'Tasks appended to note!')
                    }}
                    className="text-[10px] font-mono text-ember-spark hover:underline"
                  >
                    + Append as Tasks
                  </button>
                </div>
                <ul className="grid grid-cols-1 md:grid-cols-2 gap-2">
                  {ai.action_items.map((item, i) => (
                    <li
                      key={i}
                      className="flex items-start gap-2 text-ash-300 font-mono bg-obsidian-950 p-2 rounded border border-obsidian-800 text-[11px]"
                    >
                      <span className="w-4 h-4 rounded bg-magma/20 text-magma border border-magma/40 flex items-center justify-center text-[9px] font-bold shrink-0 mt-0.5">
                        {i + 1}
                      </span>
                      <span className="leading-relaxed">{item}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        ) : (
          <div className="text-center py-4 font-mono text-xs">
            <button type="button" onClick={() => onGenerate('insights', false)} className="btn-primary gap-2 text-xs">
              <Flame size={14} /> Run AI Synthesis
            </button>
          </div>
        )}
      </div>
    </section>
  )
}
