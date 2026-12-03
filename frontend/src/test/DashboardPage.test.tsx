import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { User } from '@supabase/supabase-js'
import { AuthContext, type AuthContextValue } from '../contexts/useAuth'
import { documentsApi, type DocumentSummary } from '../lib/api'
import { DashboardPage } from '../pages/DashboardPage'

const mockNavigate = vi.fn()
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  }
})

function makeAuthValue(): AuthContextValue {
  return {
    user: { id: 'u1', email: 'alice@example.com' } as User,
    session: null,
    displayName: 'Alice',
    loading: false,
    configured: true,
    signIn: vi.fn(),
    signUp: vi.fn(),
    signOut: vi.fn(),
  }
}

const sampleDocs: DocumentSummary[] = [
  {
    id: 'doc-1',
    owner_id: 'u1',
    title: 'Product Roadmap',
    content_preview: 'Q1 goals and milestones',
    role: 'owner',
    created_at: '2026-12-03T10:00:00Z',
    updated_at: '2026-12-03T11:00:00Z',
  },
  {
    id: 'doc-2',
    owner_id: 'u2',
    title: 'Meeting Notes',
    content_preview: 'Action items for engineering',
    role: 'viewer',
    created_at: '2026-12-03T09:00:00Z',
    updated_at: '2026-12-03T09:30:00Z',
  },
]

describe('DashboardPage', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    mockNavigate.mockReset()
  })

  afterEach(() => {
    cleanup()
  })

  it('lists documents, filters by search, creates a new doc, renames, and deletes', async () => {
    vi.spyOn(documentsApi, 'list').mockResolvedValue(sampleDocs)
    const createSpy = vi.spyOn(documentsApi, 'create').mockResolvedValue({
      ...sampleDocs[0],
      id: 'doc-new',
      title: 'Untitled Document',
    })
    const renameSpy = vi.spyOn(documentsApi, 'rename').mockResolvedValue({
      ...sampleDocs[0],
      title: 'Updated Roadmap',
    })
    const deleteSpy = vi.spyOn(documentsApi, 'delete').mockResolvedValue(undefined)

    render(
      <MemoryRouter>
        <AuthContext.Provider value={makeAuthValue()}>
          <DashboardPage />
        </AuthContext.Provider>
      </MemoryRouter>,
    )

    expect(await screen.findByText('Product Roadmap')).toBeInTheDocument()
    expect(screen.getByText('Meeting Notes')).toBeInTheDocument()

    // Viewer document does not expose rename or delete buttons.
    expect(screen.queryByLabelText('Rename Meeting Notes')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Delete Meeting Notes')).not.toBeInTheDocument()

    // Search filters list.
    fireEvent.change(screen.getByPlaceholderText('Search documents...'), {
      target: { value: 'Roadmap' },
    })
    expect(screen.getByText('Product Roadmap')).toBeInTheDocument()
    expect(screen.queryByText('Meeting Notes')).not.toBeInTheDocument()

    // Clear search and test inline rename.
    fireEvent.change(screen.getByPlaceholderText('Search documents...'), {
      target: { value: '' },
    })
    fireEvent.click(screen.getByLabelText('Rename Product Roadmap'))
    const titleInput = screen.getByLabelText('Document title')
    fireEvent.change(titleInput, { target: { value: 'Updated Roadmap' } })
    fireEvent.keyDown(titleInput, { key: 'Enter' })

    await waitFor(() => {
      expect(renameSpy).toHaveBeenCalledWith('doc-1', 'Updated Roadmap')
    })
    expect(await screen.findByText('Updated Roadmap')).toBeInTheDocument()

    // Delete via confirmation dialog.
    fireEvent.click(screen.getByLabelText('Delete Updated Roadmap'))
    expect(screen.getByText('Delete document?')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))

    await waitFor(() => {
      expect(deleteSpy).toHaveBeenCalledWith('doc-1')
    })
    expect(screen.queryByText('Updated Roadmap')).not.toBeInTheDocument()

    // Create new document navigates to editor.
    fireEvent.click(screen.getByRole('button', { name: 'New Document' }))
    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledWith('Untitled Document')
      expect(mockNavigate).toHaveBeenCalledWith('/docs/doc-new')
    })
  })

  it('validates uploaded file extensions and uploads valid files to a new document', async () => {
    vi.spyOn(documentsApi, 'list').mockResolvedValue(sampleDocs)
    const uploadSpy = vi.spyOn(documentsApi, 'upload').mockResolvedValue({
      ...sampleDocs[0],
      id: 'doc-uploaded',
      title: 'imported-notes',
      content_preview: 'Imported markdown content',
    })

    render(
      <MemoryRouter>
        <AuthContext.Provider value={makeAuthValue()}>
          <DashboardPage />
        </AuthContext.Provider>
      </MemoryRouter>,
    )

    expect(await screen.findByText('Product Roadmap')).toBeInTheDocument()
    const fileInput = screen.getByLabelText('Upload file') as HTMLInputElement

    // Reject unsupported extension before hitting API.
    const badFile = new File(['binary'], 'archive.zip', { type: 'application/zip' })
    fireEvent.change(fileInput, { target: { files: [badFile] } })
    expect(
      await screen.findByText('Unsupported file type. Please upload a .txt, .md, or .docx file.'),
    ).toBeInTheDocument()
    expect(uploadSpy).not.toHaveBeenCalled()

    // Upload valid Markdown file and navigate to imported document.
    const mdFile = new File(['# Notes\n\nHello team'], 'imported-notes.md', {
      type: 'text/markdown',
    })
    fireEvent.change(fileInput, { target: { files: [mdFile] } })
    await waitFor(() => {
      expect(uploadSpy).toHaveBeenCalledWith(mdFile)
      expect(mockNavigate).toHaveBeenCalledWith('/docs/doc-uploaded')
    })
  })
})
