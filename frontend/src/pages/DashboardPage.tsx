import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent, type DragEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import {
  FileText,
  Loader2,
  LogOut,
  Pencil,
  Plus,
  Search,
  Trash2,
  Upload,
  Users,
} from 'lucide-react'
import { useAuth } from '../contexts/useAuth'
import { documentsApi, type DocumentSummary, type EffectiveRole } from '../lib/api'

const SUPPORTED_UPLOAD_EXTENSIONS = ['.txt', '.md', '.docx'] as const
const MAX_UPLOAD_BYTES = 5 * 1024 * 1024

function formatUpdatedAt(isoString: string): string {
  const date = new Date(isoString)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  }).format(date)
}

function RoleBadge({ role }: { role: EffectiveRole }) {
  const styles: Record<EffectiveRole, string> = {
    owner: 'bg-blue-50 text-blue-700 border-blue-200',
    editor: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    viewer: 'bg-slate-100 text-slate-600 border-slate-200',
  }
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium capitalize ${styles[role]}`}
    >
      {role}
    </span>
  )
}

export function DashboardPage() {
  const navigate = useNavigate()
  const { user, displayName, signOut } = useAuth()

  const [documents, setDocuments] = useState<DocumentSummary[]>([])
  const [loading, setLoading] = useState(true)
  const [creating, setCreating] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [dragActive, setDragActive] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [query, setQuery] = useState('')

  const [editingId, setEditingId] = useState<string | null>(null)
  const [editingTitle, setEditingTitle] = useState('')
  const [pendingDelete, setPendingDelete] = useState<DocumentSummary | null>(null)
  const [deleting, setDeleting] = useState(false)
  const deleteDialogRef = useRef<HTMLDialogElement | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const loadDocuments = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const list = await documentsApi.list()
      setDocuments(list)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load documents')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    let active = true
    documentsApi
      .list()
      .then((list) => {
        if (active) setDocuments(list)
      })
      .catch((err) => {
        if (active) {
          setError(err instanceof Error ? err.message : 'Failed to load documents')
        }
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
    }
  }, [])

  const filteredDocuments = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return documents
    return documents.filter(
      (doc) =>
        doc.title.toLowerCase().includes(q) ||
        doc.content_preview.toLowerCase().includes(q),
    )
  }, [documents, query])

  async function handleCreateDocument() {
    setCreating(true)
    setError(null)
    try {
      const created = await documentsApi.create('Untitled Document')
      navigate(`/docs/${created.id}`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not create document')
      setCreating(false)
    }
  }

  async function processUploadFile(file: File) {
    const lowerName = file.name.toLowerCase()
    const hasSupportedExt = SUPPORTED_UPLOAD_EXTENSIONS.some((ext) => lowerName.endsWith(ext))
    if (!hasSupportedExt) {
      setError('Unsupported file type. Please upload a .txt, .md, or .docx file.')
      return
    }
    if (file.size === 0) {
      setError('Selected file is empty.')
      return
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      setError('File exceeds the 5 MB upload limit.')
      return
    }

    setUploading(true)
    setError(null)
    try {
      const created = await documentsApi.upload(file)
      navigate(`/docs/${created.id}`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not upload file')
      setUploading(false)
    }
  }

  function handleFileInputChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (file) {
      void processUploadFile(file)
    }
  }

  function handleDrop(event: DragEvent<HTMLElement>) {
    event.preventDefault()
    setDragActive(false)
    if (uploading || creating) return
    const file = event.dataTransfer.files?.[0]
    if (file) {
      void processUploadFile(file)
    }
  }

  function startInlineRename(doc: DocumentSummary) {
    setEditingId(doc.id)
    setEditingTitle(doc.title)
  }

  async function commitInlineRename(doc: DocumentSummary) {
    const trimmed = editingTitle.trim()
    setEditingId(null)
    if (!trimmed || trimmed === doc.title) return

    try {
      const updated = await documentsApi.rename(doc.id, trimmed)
      setDocuments((prev) => prev.map((d) => (d.id === doc.id ? updated : d)))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not rename document')
    }
  }

  function openDeleteConfirm(doc: DocumentSummary) {
    setPendingDelete(doc)
    deleteDialogRef.current?.showModal()
  }

  function closeDeleteConfirm() {
    deleteDialogRef.current?.close()
    setPendingDelete(null)
  }

  async function confirmDelete() {
    if (!pendingDelete) return
    setDeleting(true)
    try {
      await documentsApi.delete(pendingDelete.id)
      setDocuments((prev) => prev.filter((d) => d.id !== pendingDelete.id))
      closeDeleteConfirm()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not delete document')
    } finally {
      setDeleting(false)
    }
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="sticky top-0 z-20 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-4 py-3 sm:px-6">
          <Link to="/" className="flex items-center gap-2.5 shrink-0">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-blue-600 text-white">
              <FileText className="h-5 w-5" aria-hidden="true" />
            </div>
            <span className="text-lg font-semibold tracking-tight">Bugle-Docs</span>
          </Link>

          <div role="search" className="flex-1 max-w-md">
            <label htmlFor="doc-search" className="sr-only">
              Search documents
            </label>
            <div className="relative">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400"
                aria-hidden="true"
              />
              <input
                id="doc-search"
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search documents..."
                className="w-full rounded-full border border-slate-200 bg-slate-100 py-2 pl-9 pr-4 text-sm text-slate-900 placeholder:text-slate-500 focus:border-blue-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/20"
              />
            </div>
          </div>

          <div className="flex items-center gap-3 shrink-0">
            <div className="hidden sm:block text-right">
              <p className="text-sm font-medium text-slate-800">{displayName}</p>
              <p className="text-xs text-slate-500">{user?.email}</p>
            </div>
            <button
              type="button"
              onClick={() => void signOut()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              <LogOut className="h-4 w-4" aria-hidden="true" />
              <span className="hidden sm:inline">Sign out</span>
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
        <section
          onDragOver={(e) => {
            e.preventDefault()
            if (!dragActive) setDragActive(true)
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={handleDrop}
          className={`mb-8 rounded-2xl border bg-white p-6 shadow-xs flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 transition ${
            dragActive ? 'border-blue-500 ring-2 ring-blue-500/20 bg-blue-50/30' : 'border-slate-200'
          }`}
        >
          <div>
            <h1 className="text-xl font-semibold text-slate-900">Start a new document</h1>
            <p className="mt-1 text-sm text-slate-600">
              Create a blank document or upload an existing file to edit and collaborate live.
            </p>
            <p className="mt-1 text-xs text-slate-500">
              Supported upload formats: <span className="font-medium text-slate-700">.txt</span>,{' '}
              <span className="font-medium text-slate-700">.md</span>, and{' '}
              <span className="font-medium text-slate-700">.docx</span> (max 5 MB). Drag and drop
              here or click Upload File.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2.5 shrink-0">
            <input
              ref={fileInputRef}
              type="file"
              accept=".txt,.md,.docx,text/plain,text/markdown,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
              aria-label="Upload file"
              onChange={handleFileInputChange}
              className="sr-only"
            />
            <button
              type="button"
              disabled={uploading || creating}
              onClick={() => fileInputRef.current?.click()}
              className="inline-flex items-center justify-center gap-2 rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-sm font-medium text-slate-700 shadow-xs transition hover:bg-slate-50 disabled:opacity-60"
            >
              {uploading ? (
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <Upload className="h-4 w-4" aria-hidden="true" />
              )}
              {uploading ? 'Uploading...' : 'Upload File'}
            </button>
            <button
              type="button"
              disabled={creating || uploading}
              onClick={() => void handleCreateDocument()}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-blue-600 px-5 py-2.5 text-sm font-medium text-white shadow-xs transition hover:bg-blue-700 disabled:opacity-60"
            >
              {creating ? (
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <Plus className="h-4 w-4" aria-hidden="true" />
              )}
              New Document
            </button>
          </div>
        </section>

        {error && (
          <div
            role="alert"
            className="mb-6 flex items-center justify-between rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700"
          >
            <span>{error}</span>
            <button
              type="button"
              onClick={() => void loadDocuments()}
              className="font-medium underline hover:no-underline"
            >
              Retry
            </button>
          </div>
        )}

        <section aria-labelledby="recent-docs-heading">
          <div className="mb-4 flex items-center justify-between">
            <h2 id="recent-docs-heading" className="text-base font-semibold text-slate-800">
              Your documents
            </h2>
            <span className="text-xs text-slate-500">
              {filteredDocuments.length}{' '}
              {filteredDocuments.length === 1 ? 'document' : 'documents'}
            </span>
          </div>

          {loading ? (
            <div className="flex items-center justify-center rounded-2xl border border-slate-200 bg-white py-16 text-slate-500">
              <Loader2 className="h-5 w-5 animate-spin mr-2" aria-hidden="true" />
              Loading documents...
            </div>
          ) : filteredDocuments.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-slate-300 bg-white py-16 px-6 text-center">
              <FileText className="mx-auto h-10 w-10 text-slate-300" aria-hidden="true" />
              <p className="mt-3 text-sm font-medium text-slate-700">
                {query.trim()
                  ? 'No documents match your search.'
                  : 'No documents yet. Click "New Document" to get started.'}
              </p>
            </div>
          ) : (
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {filteredDocuments.map((doc) => {
                const isEditing = editingId === doc.id
                const canRename = doc.role === 'owner' || doc.role === 'editor'
                return (
                  <article
                    key={doc.id}
                    className="group flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-4 shadow-2xs transition hover:border-blue-300 hover:shadow-sm"
                  >
                    <div>
                      <div className="flex items-start justify-between gap-2">
                        {isEditing ? (
                          <input
                            type="text"
                            autoFocus
                            aria-label="Document title"
                            value={editingTitle}
                            onChange={(e) => setEditingTitle(e.target.value)}
                            onBlur={() => void commitInlineRename(doc)}
                            onKeyDown={(e) => {
                              if (e.nativeEvent.isComposing) return
                              if (e.key === 'Enter') {
                                void commitInlineRename(doc)
                              } else if (e.key === 'Escape') {
                                setEditingId(null)
                              }
                            }}
                            className="w-full rounded-md border border-blue-500 px-2 py-1 text-sm font-semibold text-slate-900 focus:outline-none"
                          />
                        ) : (
                          <Link
                            to={`/docs/${doc.id}`}
                            className="text-sm font-semibold text-slate-900 hover:text-blue-600 line-clamp-1"
                          >
                            {doc.title}
                          </Link>
                        )}
                        <RoleBadge role={doc.role} />
                      </div>

                      <Link to={`/docs/${doc.id}`} className="mt-2.5 block">
                        <p className="text-xs text-slate-500 line-clamp-3 min-h-[3rem]">
                          {doc.content_preview || 'Empty document — click to start writing.'}
                        </p>
                      </Link>
                    </div>

                    <div className="mt-4 flex items-center justify-between border-t border-slate-100 pt-3 text-xs text-slate-500">
                      <span className="inline-flex items-center gap-1">
                        {doc.role !== 'owner' && (
                          <Users className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                        )}
                        Updated {formatUpdatedAt(doc.updated_at)}
                      </span>

                      <div className="flex items-center gap-1">
                        {canRename && !isEditing && (
                          <button
                            type="button"
                            onClick={() => startInlineRename(doc)}
                            title="Rename document"
                            aria-label={`Rename ${doc.title}`}
                            className="rounded-md p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                          >
                            <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                          </button>
                        )}
                        {doc.role === 'owner' && (
                          <button
                            type="button"
                            onClick={() => openDeleteConfirm(doc)}
                            title="Delete document"
                            aria-label={`Delete ${doc.title}`}
                            className="rounded-md p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600"
                          >
                            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                          </button>
                        )}
                      </div>
                    </div>
                  </article>
                )
              })}
            </div>
          )}
        </section>
      </main>

      <dialog
        ref={deleteDialogRef}
        aria-labelledby="delete-dialog-title"
        onClose={() => setPendingDelete(null)}
        className="m-auto w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-xl backdrop:bg-slate-900/40"
      >
        <h1 id="delete-dialog-title" className="text-lg font-semibold text-slate-900">
          Delete document?
        </h1>
        <p className="mt-2 text-sm text-slate-600">
          “{pendingDelete?.title}” will be permanently deleted for you and all collaborators.
        </p>
        <div className="mt-6 flex justify-end gap-2">
          <button
            type="button"
            autoFocus
            onClick={closeDeleteConfirm}
            className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={deleting}
            onClick={() => void confirmDelete()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700 disabled:opacity-60"
          >
            {deleting && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
            Delete
          </button>
        </div>
      </dialog>
    </div>
  )
}
