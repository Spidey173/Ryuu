import { useState, useEffect, useRef, useCallback } from 'react'
import { aiApi } from '@/services/api'
import { useGenerateAI } from '@/hooks/useAI'
import type { AIMode, AIResponse } from '@/types/api'
import toast from 'react-hot-toast'

export function useNoteAI(id: string | undefined, content: string) {
  const generateAI = useGenerateAI()
  const [aiPanelOpen, setAiPanelOpen] = useState(false)
  const [aiResult, setAiResult] = useState<AIResponse | null>(null)
  const [activeAiMode, setActiveAiMode] = useState<AIMode>('insights')
  const [customPrompt, setCustomPrompt] = useState('')
  const [isStreaming, setIsStreaming] = useState(false)
  const [streamingContent, setStreamingContent] = useState('')
  const streamAbortRef = useRef<AbortController | null>(null)

  useEffect(() => {
    return () => {
      streamAbortRef.current?.abort()
    }
  }, [id])

  const handleGenerateAI = useCallback(
    async (mode: AIMode = 'insights', force = false, prompt = '') => {
      if (!id) return
      if (!content || content.trim().length < 20) {
        toast.error('Add at least 20 characters of content before running AI')
        return
      }
      setActiveAiMode(mode)
      setAiPanelOpen(true)
      try {
        const res = await generateAI.mutateAsync({
          note_id: id,
          force_regenerate: force,
          mode,
          custom_prompt: prompt || undefined,
        })
        setAiResult(res)
      } catch {
        // Handled by useGenerateAI hook
      }
    },
    [id, content, generateAI]
  )

  const handleStreamAI = useCallback(
    async (mode: AIMode = 'insights', prompt = '') => {
      if (!id) return
      if (!content || content.trim().length < 10) {
        toast.error('Add at least 10 characters before streaming AI synthesis')
        return
      }
      streamAbortRef.current?.abort()
      const controller = new AbortController()
      streamAbortRef.current = controller

      setActiveAiMode(mode)
      setAiPanelOpen(true)
      setIsStreaming(true)
      setStreamingContent('')

      await aiApi.stream(
        { note_id: id, mode, custom_prompt: prompt || customPrompt || undefined, signal: controller.signal },
        (token) => setStreamingContent((prev) => prev + token),
        () => setIsStreaming(false),
        (err) => {
          setIsStreaming(false)
          toast.error(err || 'Stream interrupted')
        }
      )
    },
    [id, content, customPrompt]
  )

  const handleCancelStream = useCallback(() => {
    streamAbortRef.current?.abort()
    setIsStreaming(false)
  }, [])

  return {
    aiPanelOpen,
    setAiPanelOpen,
    aiResult,
    activeAiMode,
    customPrompt,
    setCustomPrompt,
    isStreaming,
    streamingContent,
    setStreamingContent,
    isGenerating: generateAI.isPending,
    generateError: generateAI.isError
      ? generateAI.error?.response?.data?.detail || 'AI synthesis failed. Check provider configuration.'
      : null,
    handleGenerateAI,
    handleStreamAI,
    handleCancelStream,
  }
}
