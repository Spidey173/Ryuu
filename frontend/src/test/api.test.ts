import { describe, it, expect, vi, beforeEach } from 'vitest'
import axios from 'axios'
import {
  aiApi,
  clearAuthMemory,
  getAccessToken,
  setAccessToken,
  tryRefreshAccessToken,
} from '@/services/api'

describe('aiApi.stream SSE handling', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    clearAuthMemory()
  })

  it('streams tokens in order and invokes onDone exactly once', async () => {
    const encoder = new TextEncoder()
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode('data: {"token":"Hello ","done":false}\n\n'))
        controller.enqueue(encoder.encode('data: {"token":"Ryuu","done":false}\n\n'))
        controller.enqueue(encoder.encode('data: {"token":"","done":true}\n\n'))
        controller.close()
      },
    })

    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(stream, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
    )

    const tokens: string[] = []
    const onDone = vi.fn()
    const onError = vi.fn()

    await aiApi.stream({ note_id: 'note-1', mode: 'insights' }, (t) => tokens.push(t), onDone, onError)

    expect(tokens.join('')).toBe('Hello Ryuu')
    expect(onDone).toHaveBeenCalledTimes(1)
    expect(onError).not.toHaveBeenCalled()
  })

  it('propagates streamed error frames without invoking onDone', async () => {
    const encoder = new TextEncoder()
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode('data: {"error":"AI streaming service is temporarily unavailable","done":true}\n\n'))
        controller.close()
      },
    })

    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(stream, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
    )

    const onDone = vi.fn()
    const onError = vi.fn()

    await aiApi.stream({ note_id: 'note-1', mode: 'insights' }, undefined, onDone, onError)

    expect(onError).toHaveBeenCalledWith('AI streaming service is temporarily unavailable')
    expect(onDone).not.toHaveBeenCalled()
  })

  it('handles HTTP error status cleanly', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('Bad Gateway', { status: 502 }))
    const onError = vi.fn()
    await aiApi.stream({ note_id: 'note-1' }, undefined, undefined, onError)
    expect(onError).toHaveBeenCalledWith('Streaming failed: HTTP 502')
  })
})

describe('tryRefreshAccessToken concurrency & cookie/CSRF coordination', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    clearAuthMemory()
    document.cookie = 'ryuu_csrf_token=csrf-test-123; path=/'
  })

  it('deduplicates simultaneous refresh calls into a single /api/auth/refresh request with CSRF header', async () => {
    setAccessToken('old-access')

    const postSpy = vi.spyOn(axios, 'post').mockResolvedValue({
      data: {
        access_token: 'new-access-2',
        token_type: 'bearer',
        user: {
          id: 'u1',
          email: 'a@b.com',
          username: 'u1',
          full_name: null,
          avatar_color: '#fff',
          is_active: true,
          created_at: '2026-12-01',
        },
      },
    })

    const [t1, t2, t3] = await Promise.all([
      tryRefreshAccessToken('old-access'),
      tryRefreshAccessToken('old-access'),
      tryRefreshAccessToken('old-access'),
    ])

    expect(postSpy).toHaveBeenCalledTimes(1)
    expect(postSpy).toHaveBeenCalledWith(
      '/api/auth/refresh',
      {},
      expect.objectContaining({
        withCredentials: true,
        headers: { 'X-CSRF-Token': 'csrf-test-123' },
      })
    )
    expect(t1).toBe('new-access-2')
    expect(t2).toBe('new-access-2')
    expect(t3).toBe('new-access-2')
    expect(getAccessToken()).toBe('new-access-2')
  })

  it('reuses a token already rotated by a sibling tab without calling /api/auth/refresh', async () => {
    setAccessToken('fresh-access-from-tab-1')

    const postSpy = vi.spyOn(axios, 'post')
    const result = await tryRefreshAccessToken('stale-access-from-tab-2')

    expect(postSpy).not.toHaveBeenCalled()
    expect(result).toBe('fresh-access-from-tab-1')
  })

  it('clears in-memory access token cleanly when refresh fails', async () => {
    setAccessToken('old-access')

    vi.spyOn(axios, 'post').mockRejectedValue(new Error('401 Unauthorized'))
    const result = await tryRefreshAccessToken('old-access')

    expect(result).toBeNull()
    expect(getAccessToken()).toBeNull()
  })
})
