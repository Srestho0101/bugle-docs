import { getAccessToken } from './supabase'

export type EffectiveRole = 'owner' | 'editor' | 'viewer'
export type CollaboratorRole = 'editor' | 'viewer'

export interface DocumentSummary {
  id: string
  owner_id: string
  title: string
  content_preview: string
  role: EffectiveRole
  created_at: string
  updated_at: string
}

export interface DocumentDetail extends DocumentSummary {
  owner_email: string
  owner_display_name: string
}

export interface Collaborator {
  user_id: string
  email: string
  display_name: string
  avatar_color: string
  role: CollaboratorRole
  created_at: string
}

export interface SaveResponse {
  document_id: string
  saved: boolean
  updated_at: string
}

export class ApiError extends Error {
  readonly status: number
  readonly detail: string

  constructor(status: number, detail: string) {
    super(detail)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

export const API_BASE_URL = (
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() || 'http://localhost:8000'
).replace(/\/$/, '')

export const WS_BASE_URL = (
  (import.meta.env.VITE_WS_BASE_URL as string | undefined)?.trim() ||
  API_BASE_URL.replace(/^http/i, 'ws')
).replace(/\/$/, '')

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = await getAccessToken()
  if (!token) {
    throw new ApiError(401, 'You must be signed in to perform this action.')
  }

  const headers = new Headers(init.headers)
  headers.set('Authorization', `Bearer ${token}`)
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers,
  })

  if (!response.ok) {
    let detail = response.statusText || 'Request failed'
    try {
      const payload = (await response.json()) as { detail?: unknown }
      if (typeof payload.detail === 'string') {
        detail = payload.detail
      }
    } catch {
      // Ignore non-JSON error body
    }
    throw new ApiError(response.status, detail)
  }

  if (response.status === 204) {
    return undefined as T
  }

  return (await response.json()) as T
}

export const documentsApi = {
  list(): Promise<DocumentSummary[]> {
    return request<DocumentSummary[]>('/api/documents')
  },

  create(title = 'Untitled Document'): Promise<DocumentSummary> {
    return request<DocumentSummary>('/api/documents', {
      method: 'POST',
      body: JSON.stringify({ title }),
    })
  },

  upload(file: File, title?: string): Promise<DocumentSummary> {
    const formData = new FormData()
    formData.append('file', file)
    if (title && title.trim()) {
      formData.append('title', title.trim())
    }
    return request<DocumentSummary>('/api/documents/upload', {
      method: 'POST',
      body: formData,
    })
  },

  get(docId: string): Promise<DocumentDetail> {
    return request<DocumentDetail>(`/api/documents/${docId}`)
  },

  rename(docId: string, title: string): Promise<DocumentSummary> {
    return request<DocumentSummary>(`/api/documents/${docId}`, {
      method: 'PATCH',
      body: JSON.stringify({ title }),
    })
  },

  delete(docId: string): Promise<void> {
    return request<void>(`/api/documents/${docId}`, {
      method: 'DELETE',
    })
  },

  save(docId: string): Promise<SaveResponse> {
    return request<SaveResponse>(`/api/documents/${docId}/save`, {
      method: 'POST',
    })
  },

  listCollaborators(docId: string): Promise<Collaborator[]> {
    return request<Collaborator[]>(`/api/documents/${docId}/collaborators`)
  },

  addCollaborator(
    docId: string,
    email: string,
    role: CollaboratorRole,
  ): Promise<Collaborator> {
    return request<Collaborator>(`/api/documents/${docId}/collaborators`, {
      method: 'POST',
      body: JSON.stringify({ email, role }),
    })
  },

  removeCollaborator(docId: string, userId: string): Promise<void> {
    return request<void>(`/api/documents/${docId}/collaborators/${userId}`, {
      method: 'DELETE',
    })
  },
}
