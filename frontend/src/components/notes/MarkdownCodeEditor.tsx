import { forwardRef, useEffect, useImperativeHandle, useRef } from 'react'
import { EditorState } from '@codemirror/state'
import { EditorView, keymap, placeholder as cmPlaceholder } from '@codemirror/view'
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands'
import { markdown } from '@codemirror/lang-markdown'
import { oneDark } from '@codemirror/theme-one-dark'

export interface MarkdownCodeEditorHandle {
  insertFormatting: (prefix: string, suffix?: string, defaultText?: string) => void
}

interface MarkdownCodeEditorProps {
  value: string
  onChange: (nextValue: string) => void
  onSave?: () => void
  placeholder?: string
  minHeight?: string
}

const editorTheme = EditorView.theme({
  '&': {
    backgroundColor: 'transparent',
    fontSize: '15px',
    fontFamily: '"Plus Jakarta Sans", system-ui, sans-serif',
  },
  '.cm-content': {
    minHeight: '450px',
    padding: '8px 0',
    lineHeight: '1.7',
    caretColor: '#FF5722',
  },
  '.cm-focused': {
    outline: 'none',
  },
  '.cm-scroller': {
    fontFamily: 'inherit',
  },
})

export const MarkdownCodeEditor = forwardRef<MarkdownCodeEditorHandle, MarkdownCodeEditorProps>(
  function MarkdownCodeEditor({ value, onChange, onSave, placeholder = 'Write your notes here (Markdown supported)...' }, ref) {
    const containerRef = useRef<HTMLDivElement | null>(null)
    const viewRef = useRef<EditorView | null>(null)
    const onChangeRef = useRef(onChange)
    const onSaveRef = useRef(onSave)

    useEffect(() => {
      onChangeRef.current = onChange
      onSaveRef.current = onSave
    }, [onChange, onSave])

    useImperativeHandle(
      ref,
      () => ({
        insertFormatting: (prefix: string, suffix = '', defaultText = '') => {
          const view = viewRef.current
          if (!view) return
          const { from, to } = view.state.selection.main
          const selected = view.state.sliceDoc(from, to) || defaultText
          const inserted = `${prefix}${selected}${suffix}`
          view.dispatch({
            changes: { from, to, insert: inserted },
            selection: { anchor: from + prefix.length, head: from + prefix.length + selected.length },
          })
          view.focus()
        },
      }),
      []
    )

    useEffect(() => {
      if (!containerRef.current) return
      const state = EditorState.create({
        doc: value,
        extensions: [
          history(),
          markdown(),
          oneDark,
          editorTheme,
          EditorView.lineWrapping,
          cmPlaceholder(placeholder),
          keymap.of([
            {
              key: 'Mod-s',
              preventDefault: true,
              run: () => {
                onSaveRef.current?.()
                return true
              },
            },
            {
              key: 'Mod-b',
              preventDefault: true,
              run: (view) => {
                const { from, to } = view.state.selection.main
                const sel = view.state.sliceDoc(from, to) || 'bold'
                view.dispatch({
                  changes: { from, to, insert: `**${sel}**` },
                  selection: { anchor: from + 2, head: from + 2 + sel.length },
                })
                return true
              },
            },
            {
              key: 'Mod-i',
              preventDefault: true,
              run: (view) => {
                const { from, to } = view.state.selection.main
                const sel = view.state.sliceDoc(from, to) || 'italic'
                view.dispatch({
                  changes: { from, to, insert: `*${sel}*` },
                  selection: { anchor: from + 1, head: from + 1 + sel.length },
                })
                return true
              },
            },
            indentWithTab,
            ...defaultKeymap,
            ...historyKeymap,
          ]),
          EditorView.updateListener.of((update) => {
            if (update.docChanged) {
              onChangeRef.current(update.state.doc.toString())
            }
          }),
        ],
      })

      const view = new EditorView({ state, parent: containerRef.current })
      viewRef.current = view
      return () => {
        view.destroy()
        viewRef.current = null
      }
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [])

    useEffect(() => {
      const view = viewRef.current
      if (!view) return
      const currentDoc = view.state.doc.toString()
      if (value !== currentDoc) {
        view.dispatch({
          changes: { from: 0, to: currentDoc.length, insert: value },
        })
      }
    }, [value])

    return <div ref={containerRef} data-testid="codemirror-editor" className="flex-1 min-h-[450px]" />
  }
)
