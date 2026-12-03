import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, documentsApi } from '../lib/api'
import * as supabaseLib from '../lib/supabase'

describe('documentsApi', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('throws 401 ApiError when user is not signed in', async () => {
    vi.spyOn(supabaseLib, 'getAccessToken').mockResolvedValue(null)
    await expect(documentsApi.list()).rejects.toMatchObject({
      name: 'ApiError',
      status: 401,
    })
  })

  it('attaches Bearer token and parses JSON responses', async () => {
    vi.spyOn(supabaseLib, 'getAccessToken').mockResolvedValue('jwt-token-123')
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify([
          {
            id: 'doc-1',
            owner_id: 'user-1',
            title: 'Spec',
            content_preview: 'Hello',
            role: 'owner',
            created_at: '2026-12-03T10:00:00Z',
            updated_at: '2026-12-03T10:00:00Z',
          },
        ]),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    )

    const docs = await documentsApi.list()
    expect(docs).toHaveLength(1)
    expect(docs[0].title).toBe('Spec')
    expect(fetchSpy).toHaveBeenCalledOnce()

    const [, init] = fetchSpy.mock.calls[0]
    const headers = init?.headers as Headers
    expect(headers.get('Authorization')).toBe('Bearer jwt-token-123')
  })

  it('surfaces backend error detail as ApiError', async () => {
    vi.spyOn(supabaseLib, 'getAccessToken').mockResolvedValue('jwt-token-123')
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Viewers cannot rename documents' }), {
        status: 403,
        headers: { 'Content-Type': 'application/json' },
      }),
    )

    await expect(documentsApi.rename('doc-1', 'New Name')).rejects.toEqual(
      new ApiError(403, 'Viewers cannot rename documents'),
    )
  })

  it('sends FormData without overriding Content-Type when uploading a file', async () => {
    vi.spyOn(supabaseLib, 'getAccessToken').mockResolvedValue('jwt-token-123')
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify({
          id: 'doc-up',
          owner_id: 'user-1',
          title: 'notes',
          content_preview: 'Imported text',
          role: 'owner',
          created_at: '2026-12-03T10:00:00Z',
          updated_at: '2026-12-03T10:00:00Z',
        }),
        { status: 201, headers: { 'Content-Type': 'application/json' } },
      ),
    )

    const file = new File(['# Hello'], 'notes.md', { type: 'text/markdown' })
    const uploaded = await documentsApi.upload(file)
    expect(uploaded.id).toBe('doc-up')

    const [url, init] = fetchSpy.mock.calls[0]
    expect(String(url)).toMatch(/\/api\/documents\/upload$/)
    expect(init?.body).toBeInstanceOf(FormData)
    const headers = init?.headers as Headers
    expect(headers.get('Authorization')).toBe('Bearer jwt-token-123')
    expect(headers.has('Content-Type')).toBe(false)
  })
})
