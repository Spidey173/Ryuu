import { useState, useEffect, useCallback, useRef, RefObject } from 'react'
import { AxiosError } from 'axios'
import { useDebounce } from '@/hooks/useDebounce'
import { useUpdateNote } from '@/hooks/useNotes'
import type { ConflictDetail, Note } from '@/types/api'
import toast from 'react-hot-toast'

export type SavedStatus = 'saved' | 'saving' | 'error'

interface ResolvedConflict {
  title: string
  content: string
  version: number
  discardLocal?: boolean
}

export function useNoteAutosave(
  id: string | undefined,
  note: Note | undefined,
  titleInputRef: RefObject<HTMLInputElement>
) {
  const updateNote = useUpdateNote()
  const [title, setTitle] = useState('')
  const [content, setContent] = useState('')
  const [savedStatus, setSavedStatus] = useState<SavedStatus>('saved')
  const [conflictModalOpen, setConflictModalOpen] = useState(false)
  const [conflictData, setConflictData] = useState<ConflictDetail | null>(null)

  const initialLoadRef = useRef(true)
  const stateRef = useRef({ title: '', content: '', version: 1, isDirty: false, id: null as string | null })
  const updateNoteRef = useRef(updateNote)

  useEffect(() => {
    updateNoteRef.current = updateNote
  }, [updateNote])

  useEffect(() => {
    if (note && (initialLoadRef.current || stateRef.current.id !== note.id)) {
      setTitle(note.title || '')
      setContent(note.content || '')
      stateRef.current = {
        title: note.title || '',
        content: note.content || '',
        version: note.version || 1,
        isDirty: false,
        id: note.id,
      }
      initialLoadRef.current = false
      if ((note.title === 'Untitled Note' || note.title === 'Untitled Fragment') && !note.content) {
        setTimeout(() => {
          titleInputRef.current?.focus()
          titleInputRef.current?.select()
        }, 100)
      }
    }
  }, [note, titleInputRef])

  useEffect(() => {
    initialLoadRef.current = true
  }, [id])

  useEffect(() => {
    const flushDirty = () => {
      if (stateRef.current.isDirty && stateRef.current.id) {
        updateNoteRef.current.mutate({
          id: stateRef.current.id,
          data: { title: stateRef.current.title, content: stateRef.current.content, version: stateRef.current.version },
        })
        stateRef.current.isDirty = false
      }
    }
    window.addEventListener('beforeunload', flushDirty)
    return () => {
      window.removeEventListener('beforeunload', flushDirty)
      flushDirty()
    }
  }, [id])

  const handleError = useCallback((err: unknown) => {
    setSavedStatus('error')
    const axiosErr = err as AxiosError<{ detail?: ConflictDetail }>
    if (axiosErr.response?.status === 409 && axiosErr.response.data?.detail) {
      setConflictData(axiosErr.response.data.detail)
      setConflictModalOpen(true)
    }
  }, [])

  const saveNow = useCallback(async () => {
    if (!id) return
    setSavedStatus('saving')
    try {
      const updated = await updateNoteRef.current.mutateAsync({
        id,
        data: { title: stateRef.current.title, content: stateRef.current.content, version: stateRef.current.version },
      })
      stateRef.current.version = updated.version
      stateRef.current.isDirty = false
      setSavedStatus('saved')
    } catch (err) {
      handleError(err)
    }
  }, [id, handleError])

  const debouncedSave = useDebounce(() => {
    if (!id) return
    setSavedStatus('saving')
    updateNoteRef.current.mutate(
      { id, data: { title: stateRef.current.title, content: stateRef.current.content, version: stateRef.current.version } },
      {
        onSuccess: (updated) => {
          setSavedStatus('saved')
          stateRef.current.version = updated.version
          stateRef.current.isDirty = false
        },
        onError: handleError,
      }
    )
  }, 800)

  const updateTitle = useCallback(
    (val: string) => {
      setTitle(val)
      stateRef.current.title = val
      stateRef.current.isDirty = true
      setSavedStatus('saving')
      debouncedSave()
    },
    [debouncedSave]
  )

  const updateContent = useCallback(
    (val: string, immediate = false) => {
      setContent(val)
      stateRef.current.content = val
      stateRef.current.isDirty = true
      setSavedStatus('saving')
      if (immediate) void saveNow()
      else debouncedSave()
    },
    [debouncedSave, saveNow]
  )

  const handleConflictResolve = useCallback(
    async (resolved: ResolvedConflict) => {
      setConflictModalOpen(false)
      setTitle(resolved.title)
      setContent(resolved.content)
      stateRef.current.title = resolved.title
      stateRef.current.content = resolved.content
      stateRef.current.version = resolved.version
      if (resolved.discardLocal) {
        stateRef.current.isDirty = false
        setSavedStatus('saved')
        toast.success('Loaded server version')
        return
      }
      if (!id) return
      try {
        const updated = await updateNoteRef.current.mutateAsync({
          id,
          data: { title: resolved.title, content: resolved.content, version: resolved.version },
        })
        stateRef.current.version = updated.version
        stateRef.current.isDirty = false
        setSavedStatus('saved')
        toast.success('Conflict resolved and saved!')
      } catch {
        toast.error('Failed to resolve conflict')
      }
    },
    [id]
  )

  return {
    title,
    content,
    savedStatus,
    conflictModalOpen,
    conflictData,
    setConflictModalOpen,
    updateTitle,
    updateContent,
    saveNow,
    handleConflictResolve,
  }
}
