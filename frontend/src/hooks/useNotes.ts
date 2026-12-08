import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import { notesApi } from '@/services/api'
import type { IndexingJob, Note, NoteListParams, NoteUpdatePayload } from '@/types/api'
import toast from 'react-hot-toast'

export const NOTES_KEY = 'notes'

export function useNotes(params: NoteListParams = {}) {
  return useQuery<Note[]>({
    queryKey: [NOTES_KEY, params],
    queryFn: () => notesApi.list(params),
  })
}

export function useNote(id?: string) {
  return useQuery<Note>({
    queryKey: [NOTES_KEY, id],
    queryFn: () => notesApi.get(id!),
    enabled: !!id,
  })
}

export function useNoteIndexingStatus(id?: string) {
  return useQuery<IndexingJob | null>({
    queryKey: [NOTES_KEY, id, 'indexing-status'],
    queryFn: () => notesApi.indexingStatus(id!),
    enabled: !!id,
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status === 'pending' || status === 'processing' ? 3000 : false
    },
  })
}

export function useCreateNote() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: notesApi.create,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: [NOTES_KEY] })
    },
    onError: (err: AxiosError<{ detail?: string }>) => {
      toast.error(err.response?.data?.detail || 'Failed to create note')
    },
  })
}

export function useUpdateNote() {
  const qc = useQueryClient()
  return useMutation<
    Note,
    AxiosError<{ detail?: unknown }>,
    { id: string; data: NoteUpdatePayload },
    { prev?: Note }
  >({
    mutationFn: ({ id, data }) => notesApi.update(id, data),
    onMutate: async ({ id, data }) => {
      await qc.cancelQueries({ queryKey: [NOTES_KEY, id] })
      const prev = qc.getQueryData<Note>([NOTES_KEY, id])
      qc.setQueryData<Note | undefined>([NOTES_KEY, id], (old) => (old ? { ...old, ...data } : old))
      return { prev }
    },
    onSuccess: (updatedNote) => {
      qc.setQueryData([NOTES_KEY, updatedNote.id], updatedNote)
      qc.setQueriesData<Note[] | undefined>({ queryKey: [NOTES_KEY] }, (old) => {
        if (Array.isArray(old)) {
          return old.map((n) => (n.id === updatedNote.id ? { ...n, ...updatedNote } : n))
        }
        return old
      })
    },
    onError: (err, vars, ctx) => {
      if (ctx?.prev) qc.setQueryData([NOTES_KEY, vars.id], ctx.prev)
      if (err.response?.status !== 409) {
        toast.error('Failed to save note')
      }
    },
  })
}

export function useDeleteNote() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => notesApi.delete(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: [NOTES_KEY] })
      toast.success('Note deleted')
    },
    onError: () => toast.error('Failed to delete note'),
  })
}

export function useToggleShare() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => notesApi.toggleShare(id),
    onSuccess: (data) => {
      qc.setQueryData([NOTES_KEY, data.id], data)
      qc.invalidateQueries({ queryKey: [NOTES_KEY] })
      toast.success(data.is_public ? 'Note is now public' : 'Note is now private')
    },
  })
}
