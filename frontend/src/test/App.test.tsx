import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Navigate, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { User } from '@supabase/supabase-js'
import { AuthContext, type AuthContextValue } from '../contexts/useAuth'
import { AuthPage } from '../pages/AuthPage'

function renderGuardedRoutes(user: User | null, initialPath: string) {
  const authValue: AuthContextValue = {
    user,
    session: null,
    displayName: 'Tester',
    loading: false,
    configured: true,
    signIn: vi.fn(),
    signUp: vi.fn(),
    signOut: vi.fn(),
  }

  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <AuthContext.Provider value={authValue}>
        <Routes>
          <Route
            path="/login"
            element={user ? <Navigate to="/" replace /> : <AuthPage />}
          />
          <Route
            path="/"
            element={user ? <div>Protected Dashboard</div> : <Navigate to="/login" replace />}
          />
        </Routes>
      </AuthContext.Provider>
    </MemoryRouter>,
  )
}

describe('Route auth guards', () => {
  afterEach(() => {
    cleanup()
  })

  it('redirects unauthenticated users from / to /login', () => {
    renderGuardedRoutes(null, '/')
    expect(screen.getByRole('heading', { name: 'Bugle-Docs' })).toBeInTheDocument()
    expect(screen.getByLabelText('Email address')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Sign in' })).toHaveLength(2)
  })

  it('redirects authenticated users from /login to /', () => {
    renderGuardedRoutes({ id: 'u1', email: 'a@example.com' } as User, '/login')
    expect(screen.getByText('Protected Dashboard')).toBeInTheDocument()
  })
})
