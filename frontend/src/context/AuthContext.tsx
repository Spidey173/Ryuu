import { createContext, useContext, useState, useCallback, useEffect, ReactNode } from 'react'
import { AxiosError } from 'axios'
import {
  authApi,
  broadcastAuthCleared,
  clearAuthMemory,
  setAccessToken,
  tryRefreshAccessToken,
} from '@/services/api'
import type { TokenResponse, User } from '@/types/api'

interface AuthActionResult {
  success: boolean
  error?: string
}

interface SignupPayload {
  email: string
  username: string
  password: string
  full_name?: string
}

interface AuthContextValue {
  user: User | null
  isLoading: boolean
  isInitializing: boolean
  isAuthenticated: boolean
  login: (email: string, password: string) => Promise<AuthActionResult>
  signup: (payload: SignupPayload) => Promise<AuthActionResult>
  logout: () => Promise<void>
  refreshUser: () => Promise<void>
}

const AuthContext = createContext<AuthContextValue | null>(null)

function extractAuthError(err: unknown, fallback: string): string {
  const axiosErr = err as AxiosError<{ detail?: string | Array<{ msg: string }> }>
  const detail = axiosErr.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map((d) => d.msg).join(', ')
  return fallback
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [isLoading, setIsLoading] = useState(false)
  const [isInitializing, setIsInitializing] = useState(true)

  useEffect(() => {
    let mounted = true
    async function bootstrapSession() {
      try {
        const token = await tryRefreshAccessToken()
        if (token && mounted) {
          const me = await authApi.me()
          if (mounted) setUser(me)
        }
      } catch {
        clearAuthMemory()
      } finally {
        if (mounted) setIsInitializing(false)
      }
    }
    void bootstrapSession()
    return () => {
      mounted = false
    }
  }, [])

  const persistSession = useCallback((userData: User, accessToken: string) => {
    setAccessToken(accessToken)
    setUser(userData)
  }, [])

  const authenticate = useCallback(
    async (requestFn: () => Promise<TokenResponse>, fallbackError: string): Promise<AuthActionResult> => {
      setIsLoading(true)
      try {
        const data = await requestFn()
        persistSession(data.user, data.access_token)
        return { success: true }
      } catch (err) {
        return { success: false, error: extractAuthError(err, fallbackError) }
      } finally {
        setIsLoading(false)
      }
    },
    [persistSession]
  )

  const login = useCallback(
    (email: string, password: string) =>
      authenticate(() => authApi.login({ email, password }), 'Login failed'),
    [authenticate]
  )

  const signup = useCallback(
    (payload: SignupPayload) => authenticate(() => authApi.signup(payload), 'Signup failed'),
    [authenticate]
  )

  const logout = useCallback(async () => {
    try {
      await authApi.logout()
    } catch {
      // Best-effort server-side cookie & family revocation
    }
    broadcastAuthCleared()
    setUser(null)
    window.location.href = '/login'
  }, [])

  const refreshUser = useCallback(async () => {
    try {
      const data = await authApi.me()
      setUser(data)
    } catch {
      void logout()
    }
  }, [logout])

  return (
    <AuthContext.Provider
      value={{
        user,
        isLoading,
        isInitializing,
        login,
        signup,
        logout,
        refreshUser,
        isAuthenticated: !!user,
      }}
    >
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used within AuthProvider')
  return ctx
}
