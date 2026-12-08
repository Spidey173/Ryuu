import axios, { AxiosError, InternalAxiosRequestConfig } from 'axios'
import type {
  AIMode,
  AIRequestPayload,
  AIResponse,
  DashboardStats,
  EvalRun,
  IndexingJob,
  Note,
  NoteCreatePayload,
  NoteListParams,
  NoteUpdatePayload,
  Tag,
  TokenResponse,
  User,
  VaultQueryResponse,
  VaultStatusResponse,
} from '@/types/api'

const BASE_URL = import.meta.env.VITE_API_URL || ''
const AUTH_CHANNEL_NAME = 'ryuu_auth_sync'
const REFRESH_LOCK_NAME = 'ryuu_auth_refresh_lock'
const CSRF_COOKIE_NAME = 'ryuu_csrf_token'

// Access token is stored strictly in memory (never localStorage/sessionStorage).
// Refresh token is stored in an HttpOnly, SameSite=Strict cookie managed by the server.
let inMemoryAccessToken: string | null = null

export function setAccessToken(token: string | null): void {
  inMemoryAccessToken = token
}

export function getAccessToken(): string | null {
  return inMemoryAccessToken
}

export function clearAuthMemory(): void {
  inMemoryAccessToken = null
}

export function getCsrfToken(): string | null {
  if (typeof document === 'undefined') return null
  const prefix = `${CSRF_COOKIE_NAME}=`
  const parts = document.cookie.split(';')
  for (const part of parts) {
    const trimmed = part.trim()
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length))
    }
  }
  return null
}

export const apiClient = axios.create({
  baseURL: BASE_URL,
  withCredentials: true,
  headers: { 'Content-Type': 'application/json' },
})

interface RetryableConfig extends InternalAxiosRequestConfig {
  _retry?: boolean
}

type AuthSyncMessage =
  | { type: 'TOKEN_REFRESHED'; access_token: string }
  | { type: 'AUTH_CLEARED' }

const authChannel: BroadcastChannel | null =
  typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel(AUTH_CHANNEL_NAME) : null

if (authChannel) {
  authChannel.onmessage = (event: MessageEvent<AuthSyncMessage>) => {
    const msg = event.data
    if (!msg) return
    if (msg.type === 'TOKEN_REFRESHED') {
      inMemoryAccessToken = msg.access_token
    } else if (msg.type === 'AUTH_CLEARED') {
      inMemoryAccessToken = null
    }
  }
}

export function broadcastAuthCleared(): void {
  inMemoryAccessToken = null
  authChannel?.postMessage({ type: 'AUTH_CLEARED' } satisfies AuthSyncMessage)
}

let inTabRefreshPromise: Promise<string | null> | null = null

async function runWithCrossTabLock<T>(fn: () => Promise<T>): Promise<T> {
  const nav = typeof navigator !== 'undefined' ? navigator : undefined
  if (nav && 'locks' in nav && nav.locks && typeof nav.locks.request === 'function') {
    return nav.locks.request(REFRESH_LOCK_NAME, async () => fn())
  }
  return fn()
}

/**
 * Coordinates HttpOnly-cookie refresh-token rotation across simultaneous requests AND tabs:
 * 1. Deduplicates concurrent 401s within the same tab via `inTabRefreshPromise`.
 * 2. Acquires a cross-tab Web Lock (`navigator.locks`) when supported.
 * 3. Re-checks `inMemoryAccessToken` inside the lock; if a sibling tab already rotated and
 *    broadcasted a newer token while we waited, reuses it WITHOUT calling `/api/auth/refresh`.
 * 4. Sends the double-submit `X-CSRF-Token` header with `withCredentials: true`.
 */
export async function tryRefreshAccessToken(failedAccessToken?: string | null): Promise<string | null> {
  if (inTabRefreshPromise) {
    return inTabRefreshPromise
  }

  inTabRefreshPromise = runWithCrossTabLock(async () => {
    if (failedAccessToken && inMemoryAccessToken && inMemoryAccessToken !== failedAccessToken) {
      return inMemoryAccessToken
    }

    const csrfToken = getCsrfToken()
    if (!csrfToken) {
      // No CSRF cookie means no active cookie session
      return null
    }

    try {
      const res = await axios.post<TokenResponse>(
        `${BASE_URL}/api/auth/refresh`,
        {},
        {
          withCredentials: true,
          headers: { 'X-CSRF-Token': csrfToken },
        }
      )
      const { access_token } = res.data
      inMemoryAccessToken = access_token
      authChannel?.postMessage({
        type: 'TOKEN_REFRESHED',
        access_token,
      } satisfies AuthSyncMessage)
      return access_token
    } catch {
      inMemoryAccessToken = null
      authChannel?.postMessage({ type: 'AUTH_CLEARED' } satisfies AuthSyncMessage)
      return null
    }
  }).finally(() => {
    inTabRefreshPromise = null
  })

  return inTabRefreshPromise
}

// Inject in-memory access token on every request
apiClient.interceptors.request.use((config) => {
  if (inMemoryAccessToken) {
    config.headers.Authorization = `Bearer ${inMemoryAccessToken}`
  }
  return config
})

// Handle 401 globally with cross-tab coordinated refresh rotation
apiClient.interceptors.response.use(
  (res) => res,
  async (error: AxiosError) => {
    const originalConfig = error.config as RetryableConfig | undefined
    const url = originalConfig?.url || ''
    const isAuthEndpoint =
      url.includes('/auth/login') || url.includes('/auth/signup') || url.includes('/auth/refresh')
    const isPublicEndpoint = url.includes('/notes/public')

    if (error.response?.status === 401 && !isAuthEndpoint && !isPublicEndpoint) {
      if (originalConfig && !originalConfig._retry) {
        originalConfig._retry = true
        const failedHeader = String(originalConfig.headers?.Authorization || '')
        const failedToken = failedHeader.startsWith('Bearer ') ? failedHeader.slice(7) : null
        const newToken = await tryRefreshAccessToken(failedToken)
        if (newToken) {
          originalConfig.headers.Authorization = `Bearer ${newToken}`
          return apiClient(originalConfig)
        }
      }
      inMemoryAccessToken = null
      if (typeof window !== 'undefined' && window.location.pathname !== '/login') {
        window.location.href = '/login'
      }
    }
    return Promise.reject(error)
  }
)

export const authApi = {
  signup: (data: { email: string; username: string; password: string; full_name?: string }) =>
    apiClient.post<TokenResponse>('/api/auth/signup', data).then((r) => r.data),
  login: (data: { email: string; password: string }) =>
    apiClient.post<TokenResponse>('/api/auth/login', data).then((r) => r.data),
  refresh: () => {
    const csrf = getCsrfToken()
    return apiClient
      .post<TokenResponse>(
        '/api/auth/refresh',
        {},
        { headers: csrf ? { 'X-CSRF-Token': csrf } : {} }
      )
      .then((r) => r.data)
  },
  logout: () => {
    const csrf = getCsrfToken()
    return apiClient.post(
      '/api/auth/logout',
      {},
      { headers: csrf ? { 'X-CSRF-Token': csrf } : {} }
    )
  },
  me: () => apiClient.get<User>('/api/auth/me').then((r) => r.data),
}

export const notesApi = {
  list: (params?: NoteListParams) =>
    apiClient.get<Note[]>('/api/notes', { params }).then((r) => r.data),
  get: (id: string) => apiClient.get<Note>(`/api/notes/${id}`).then((r) => r.data),
  create: (data: NoteCreatePayload) => apiClient.post<Note>('/api/notes', data).then((r) => r.data),
  update: (id: string, data: NoteUpdatePayload) =>
    apiClient.patch<Note>(`/api/notes/${id}`, data).then((r) => r.data),
  delete: (id: string) => apiClient.delete(`/api/notes/${id}`),
  toggleShare: (id: string) => apiClient.post<Note>(`/api/notes/${id}/share`).then((r) => r.data),
  getPublic: (token: string) => apiClient.get<Note>(`/api/notes/public/${token}`).then((r) => r.data),
  indexingStatus: (id: string) =>
    apiClient.get<IndexingJob | null>(`/api/notes/${id}/indexing-status`).then((r) => r.data),
}

export const tagsApi = {
  list: () => apiClient.get<Tag[]>('/api/tags').then((r) => r.data),
  create: (data: { name: string; color?: string }) =>
    apiClient.post<Tag>('/api/tags', data).then((r) => r.data),
  delete: (id: string) => apiClient.delete(`/api/tags/${id}`),
}

export interface StreamOptions {
  note_id: string
  mode?: AIMode
  custom_prompt?: string
  signal?: AbortSignal
}

export const aiApi = {
  generate: (data: AIRequestPayload) =>
    apiClient.post<AIResponse>('/api/ai/generate', data).then((r) => r.data),
  askVault: (data: { query: string; top_k?: number }) =>
    apiClient.post<VaultQueryResponse>('/api/ai/ask-vault', data).then((r) => r.data),
  vaultStatus: () => apiClient.get<VaultStatusResponse>('/api/ai/vault-status').then((r) => r.data),
  indexingJobs: () => apiClient.get<IndexingJob[]>('/api/ai/indexing-jobs').then((r) => r.data),
  reindex: () =>
    apiClient.post<{ enqueued_notes: number; embedding_model: string }>('/api/ai/reindex').then((r) => r.data),
  evals: () => apiClient.get<EvalRun[]>('/api/ai/evals').then((r) => r.data),
  runEval: () => apiClient.post<EvalRun>('/api/ai/evals/run').then((r) => r.data),
  stream: async (
    { note_id, mode, custom_prompt, signal }: StreamOptions,
    onToken?: (token: string) => void,
    onDone?: () => void,
    onError?: (err: string) => void
  ): Promise<void> => {
    let completed = false
    const finishOnce = () => {
      if (!completed) {
        completed = true
        onDone?.()
      }
    }

    try {
      const token = inMemoryAccessToken
      const response = await fetch(`${BASE_URL}/api/ai/stream`, {
        method: 'POST',
        credentials: 'include',
        signal,
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ note_id, mode, custom_prompt }),
      })

      if (!response.ok) {
        throw new Error(`Streaming failed: HTTP ${response.status}`)
      }
      if (!response.body) {
        throw new Error('Streaming response body is empty')
      }

      const reader = response.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''

      while (true) {
        const { value, done } = await reader.read()
        if (done) break

        buffer += decoder.decode(value, { stream: true })
        const events = buffer.split('\n\n')
        buffer = events.pop() ?? ''

        for (const event of events) {
          const trimmed = event.trim()
          if (!trimmed.startsWith('data: ')) continue
          try {
            const payload = JSON.parse(trimmed.slice(6)) as {
              token?: string
              done?: boolean
              error?: string
            }
            if (payload.error) {
              completed = true
              onError?.(payload.error)
              return
            }
            if (payload.token) {
              onToken?.(payload.token)
            }
            if (payload.done) {
              finishOnce()
              return
            }
          } catch {
            // Ignore malformed SSE frame
          }
        }
      }
      finishOnce()
    } catch (err: unknown) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        finishOnce()
        return
      }
      const message = err instanceof Error ? err.message : 'Stream connection severed'
      onError?.(message)
    }
  },
}

export const dashboardApi = {
  stats: () => apiClient.get<DashboardStats>('/api/dashboard/stats').then((r) => r.data),
}
