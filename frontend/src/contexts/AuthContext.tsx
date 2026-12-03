import { useEffect, useMemo, useState, type ReactNode } from 'react'
import type { Session, User } from '@supabase/supabase-js'
import { isSupabaseConfigured, supabase } from '../lib/supabase'
import { AuthContext, type AuthContextValue } from './useAuth'

function deriveDisplayName(user: User | null): string {
  if (!user) return 'Guest'
  const meta = user.user_metadata as Record<string, unknown> | undefined
  const fromMeta = meta?.display_name ?? meta?.full_name ?? meta?.name
  if (typeof fromMeta === 'string' && fromMeta.trim()) {
    return fromMeta.trim()
  }
  if (user.email) {
    return user.email.split('@')[0]
  }
  return 'Collaborator'
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null)
  const [loading, setLoading] = useState<boolean>(isSupabaseConfigured)

  useEffect(() => {
    if (!supabase) return

    let mounted = true
    supabase.auth.getSession().then(({ data }) => {
      if (!mounted) return
      setSession(data.session)
      setLoading(false)
    })

    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange((_event, nextSession) => {
      setSession(nextSession)
      setLoading(false)
    })

    return () => {
      mounted = false
      subscription.unsubscribe()
    }
  }, [])

  const value = useMemo<AuthContextValue>(
    () => ({
      user: session?.user ?? null,
      session,
      displayName: deriveDisplayName(session?.user ?? null),
      loading,
      configured: isSupabaseConfigured,
      async signIn(email: string, password: string) {
        if (!supabase) throw new Error('Supabase environment variables are not configured.')
        const { error } = await supabase.auth.signInWithPassword({ email, password })
        if (error) throw error
      },
      async signUp(email: string, password: string, displayName: string) {
        if (!supabase) throw new Error('Supabase environment variables are not configured.')
        const { data, error } = await supabase.auth.signUp({
          email,
          password,
          options: {
            data: { display_name: displayName.trim() },
          },
        })
        if (error) throw error
        return { needsEmailConfirmation: !data.session }
      },
      async signOut() {
        if (!supabase) return
        const { error } = await supabase.auth.signOut()
        if (error) throw error
      },
    }),
    [session, loading],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
