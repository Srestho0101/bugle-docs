import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Loader2, Trash2, UserPlus, X } from 'lucide-react'
import {
  documentsApi,
  type Collaborator,
  type CollaboratorRole,
  type EffectiveRole,
} from '../lib/api'

interface ShareModalProps {
  docId: string
  docTitle: string
  callerRole: EffectiveRole
  open: boolean
  onClose: () => void
}

export function ShareModal({
  docId,
  docTitle,
  callerRole,
  open,
  onClose,
}: ShareModalProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null)
  const [collaborators, setCollaborators] = useState<Collaborator[]>([])
  const [loading, setLoading] = useState(false)
  const [email, setEmail] = useState('')
  const [role, setRole] = useState<CollaboratorRole>('editor')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return

    if (open && !dialog.open) {
      dialog.showModal()
      setError(null)
      setLoading(true)
      documentsApi
        .listCollaborators(docId)
        .then((items) => setCollaborators(items))
        .catch((err) =>
          setError(err instanceof Error ? err.message : 'Failed to load collaborators'),
        )
        .finally(() => setLoading(false))
    } else if (!open && dialog.open) {
      dialog.close()
    }
  }, [open, docId])

  async function handleShare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const trimmed = email.trim().toLowerCase()
    if (!trimmed) return

    setSubmitting(true)
    setError(null)
    try {
      const added = await documentsApi.addCollaborator(docId, trimmed, role)
      setCollaborators((prev) => {
        const exists = prev.some((c) => c.user_id === added.user_id)
        if (exists) {
          return prev.map((c) => (c.user_id === added.user_id ? added : c))
        }
        return [...prev, added]
      })
      setEmail('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not share document')
    } finally {
      setSubmitting(false)
    }
  }

  async function handleRemove(userId: string) {
    setError(null)
    try {
      await documentsApi.removeCollaborator(docId, userId)
      setCollaborators((prev) => prev.filter((c) => c.user_id !== userId))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not remove collaborator')
    }
  }

  const isOwner = callerRole === 'owner'

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="share-modal-title"
      onClose={onClose}
      className="m-auto w-full max-w-lg rounded-2xl border border-slate-200 bg-white p-6 shadow-xl backdrop:bg-slate-900/40"
    >
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 id="share-modal-title" className="text-lg font-semibold text-slate-900">
            Share “{docTitle}”
          </h1>
          <p className="mt-0.5 text-xs text-slate-500">
            {isOwner
              ? 'Invite registered users by email as editors or viewers.'
              : 'View who has access to this document.'}
          </p>
        </div>
        <button
          type="button"
          aria-label="Close share dialog"
          onClick={onClose}
          className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      {isOwner && (
        <form onSubmit={handleShare} className="mt-5 flex flex-col gap-3 sm:flex-row">
          <div className="flex-1">
            <label htmlFor="share-email" className="sr-only">
              Collaborator email
            </label>
            <input
              id="share-email"
              name="email"
              type="email"
              required
              autoFocus
              autoComplete="email"
              autoCorrect="off"
              autoCapitalize="none"
              spellCheck={false}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="teammate@example.com"
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
            />
          </div>

          <div>
            <label htmlFor="share-role" className="sr-only">
              Access role
            </label>
            <select
              id="share-role"
              name="role"
              value={role}
              onChange={(e) => setRole(e.target.value as CollaboratorRole)}
              className="h-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 focus:border-blue-600 focus:outline-none"
            >
              <option value="editor">Editor</option>
              <option value="viewer">Viewer</option>
            </select>
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-60"
          >
            {submitting ? (
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            ) : (
              <UserPlus className="h-4 w-4" aria-hidden="true" />
            )}
            Invite
          </button>
        </form>
      )}

      <div aria-live="polite" className="mt-3">
        {error && (
          <p className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
            {error}
          </p>
        )}
      </div>

      <div className="mt-5">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          People with access
        </h2>
        {loading ? (
          <div className="flex items-center py-6 text-sm text-slate-500">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden="true" />
            Loading collaborators...
          </div>
        ) : collaborators.length === 0 ? (
          <p className="py-5 text-sm text-slate-500">
            Only you have access to this document right now.
          </p>
        ) : (
          <ul className="mt-2 divide-y divide-slate-100 max-h-60 overflow-y-auto">
            {collaborators.map((collab) => (
              <li
                key={collab.user_id}
                className="flex items-center justify-between gap-3 py-2.5"
              >
                <div className="flex items-center gap-2.5 min-w-0">
                  <span
                    className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-xs font-semibold text-white"
                    style={{ backgroundColor: collab.avatar_color }}
                    aria-hidden="true"
                  >
                    {collab.display_name.slice(0, 1).toUpperCase()}
                  </span>
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-slate-900">
                      {collab.display_name}
                    </p>
                    <p className="truncate text-xs text-slate-500">{collab.email}</p>
                  </div>
                </div>

                <div className="flex items-center gap-2 shrink-0">
                  <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-xs font-medium capitalize text-slate-700">
                    {collab.role}
                  </span>
                  {isOwner && (
                    <button
                      type="button"
                      onClick={() => void handleRemove(collab.user_id)}
                      aria-label={`Remove ${collab.display_name}`}
                      className="rounded-md p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600"
                    >
                      <Trash2 className="h-4 w-4" aria-hidden="true" />
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="mt-6 flex justify-end">
        <button
          type="button"
          onClick={onClose}
          className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          Done
        </button>
      </div>
    </dialog>
  )
}
