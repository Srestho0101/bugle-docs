import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import Collaboration from '@tiptap/extension-collaboration'
import CollaborationCaret from '@tiptap/extension-collaboration-caret'
import Placeholder from '@tiptap/extension-placeholder'
import TextAlign from '@tiptap/extension-text-align'
import { EditorContent, useEditor } from '@tiptap/react'
import StarterKit from '@tiptap/starter-kit'
import {
  ArrowLeft,
  CheckCircle2,
  CloudOff,
  Loader2,
  Lock,
  Save,
  Share2,
} from 'lucide-react'
import { WebsocketProvider } from 'y-websocket'
import * as Y from 'yjs'
import { EditorToolbar } from '../components/EditorToolbar'
import { ShareModal } from '../components/ShareModal'
import { useAuth } from '../contexts/useAuth'
import {
  documentsApi,
  WS_BASE_URL,
  type DocumentDetail,
  type EffectiveRole,
} from '../lib/api'
import { getAccessToken, pickCursorColor } from '../lib/supabase'

interface PeerPresence {
  clientId: number
  name: string
  color: string
}

type SyncState = 'connecting' | 'syncing' | 'saved' | 'disconnected' | 'denied'

function TipTapEditorSurface({
  ydoc,
  provider,
  readOnly,
  userName,
  userColor,
  onSyncStateChange,
  onPeersChange,
}: {
  ydoc: Y.Doc
  provider: WebsocketProvider
  readOnly: boolean
  userName: string
  userColor: string
  onSyncStateChange: (state: SyncState) => void
  onPeersChange: (peers: PeerPresence[]) => void
}) {
  const saveTimerRef = useRef<number | null>(null)

  const extensions = useMemo(
    () => [
      StarterKit.configure({
        undoRedo: false,
        link: {
          openOnClick: false,
          autolink: true,
        },
      }),
      TextAlign.configure({
        types: ['heading', 'paragraph'],
      }),
      Placeholder.configure({
        placeholder: readOnly
          ? 'This document is read-only.'
          : 'Start typing your document...',
      }),
      Collaboration.configure({
        document: ydoc,
      }),
      CollaborationCaret.configure({
        provider,
        user: {
          name: userName,
          color: userColor,
        },
      }),
    ],
    [ydoc, provider, readOnly, userName, userColor],
  )

  const editor = useEditor(
    {
      extensions,
      editable: !readOnly,
      editorProps: {
        attributes: {
          class:
            'bugle-prose min-h-[72vh] w-full focus:outline-none text-slate-800 leading-relaxed',
        },
      },
    },
    [extensions, readOnly],
  )

  useEffect(() => {
    const handleStatus = ({ status }: { status: 'connected' | 'disconnected' | 'connecting' }) => {
      if (status === 'connecting') onSyncStateChange('connecting')
      else if (status === 'disconnected') onSyncStateChange('disconnected')
      else if (provider.synced) onSyncStateChange('saved')
    }

    const handleSync = (isSynced: boolean) => {
      if (isSynced) onSyncStateChange('saved')
    }

    const handleClosed = ({ code }: { code: number }) => {
      if (code === 4001 || code === 4003 || code === 4004) {
        onSyncStateChange('denied')
      }
    }

    const handleDocUpdate = (_update: Uint8Array, origin: unknown) => {
      // Only local edits trigger the transient "Saving..." indicator.
      if (origin === provider) return
      onSyncStateChange('syncing')
      if (saveTimerRef.current !== null) {
        window.clearTimeout(saveTimerRef.current)
      }
      saveTimerRef.current = window.setTimeout(() => {
        if (provider.wsconnected) {
          onSyncStateChange('saved')
        }
      }, 2200)
    }

    const handleAwareness = () => {
      const states = provider.awareness.getStates()
      const peers: PeerPresence[] = []
      states.forEach((state, clientId) => {
        const u = state.user as { name?: unknown; color?: unknown } | undefined
        if (u && typeof u.name === 'string') {
          peers.push({
            clientId,
            name: u.name,
            color: typeof u.color === 'string' ? u.color : '#2563eb',
          })
        }
      })
      onPeersChange(peers)
    }

    provider.on('status', handleStatus)
    provider.on('sync', handleSync)
    provider.on('closed', handleClosed)
    ydoc.on('update', handleDocUpdate)
    provider.awareness.on('change', handleAwareness)
    handleAwareness()

    return () => {
      if (saveTimerRef.current !== null) {
        window.clearTimeout(saveTimerRef.current)
      }
      provider.off('status', handleStatus)
      provider.off('sync', handleSync)
      provider.off('closed', handleClosed)
      ydoc.off('update', handleDocUpdate)
      provider.awareness.off('change', handleAwareness)
    }
  }, [ydoc, provider, onSyncStateChange, onPeersChange])

  return (
    <div className="flex flex-1 flex-col">
      <EditorToolbar editor={editor} readOnly={readOnly} />
      <div className="flex-1 overflow-y-auto bg-slate-100 px-4 py-8 sm:px-8">
        <div className="mx-auto max-w-4xl rounded-xl border border-slate-200 bg-white px-8 py-10 shadow-sm sm:px-14 sm:py-12">
          <EditorContent editor={editor} />
        </div>
      </div>
    </div>
  )
}

function SyncBadge({ syncState, role }: { syncState: SyncState; role: EffectiveRole }) {
  if (role === 'viewer') {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-700">
        <Lock className="h-3.5 w-3.5" aria-hidden="true" />
        Read-only
      </span>
    )
  }

  if (syncState === 'syncing' || syncState === 'connecting') {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-blue-200 bg-blue-50 px-2.5 py-1 text-xs font-medium text-blue-700">
        <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
        {syncState === 'connecting' ? 'Connecting...' : 'Saving...'}
      </span>
    )
  }

  if (syncState === 'disconnected' || syncState === 'denied') {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-1 text-xs font-medium text-amber-800">
        <CloudOff className="h-3.5 w-3.5" aria-hidden="true" />
        {syncState === 'denied' ? 'Access closed' : 'Reconnecting...'}
      </span>
    )
  }

  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-700">
      <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
      Saved
    </span>
  )
}

export function DocumentEditorPage() {
  const { docId } = useParams<{ docId: string }>()
  if (!docId) return null
  return <DocumentEditorInner key={docId} docId={docId} />
}

function DocumentEditorInner({ docId }: { docId: string }) {
  const { user, displayName } = useAuth()

  const [doc, setDoc] = useState<DocumentDetail | null>(null)
  const [titleInput, setTitleInput] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [collab, setCollab] = useState<{ ydoc: Y.Doc; provider: WebsocketProvider } | null>(
    null,
  )
  const [syncState, setSyncState] = useState<SyncState>('connecting')
  const [peers, setPeers] = useState<PeerPresence[]>([])
  const [savingExplicit, setSavingExplicit] = useState(false)
  const [shareOpen, setShareOpen] = useState(false)

  useEffect(() => {
    let active = true

    documentsApi
      .get(docId)
      .then((detail) => {
        if (!active) return
        setDoc(detail)
        setTitleInput(detail.title)
        setError(null)
      })
      .catch((err) => {
        if (!active) return
        setError(err instanceof Error ? err.message : 'Unable to load document')
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
    }
  }, [docId])

  useEffect(() => {
    if (!docId || !doc) return
    let cancelled = false
    let localDoc: Y.Doc | null = null
    let localProvider: WebsocketProvider | null = null

    getAccessToken().then((token) => {
      if (cancelled || !token) return
      localDoc = new Y.Doc()
      localProvider = new WebsocketProvider(`${WS_BASE_URL}/ws/docs`, docId, localDoc, {
        params: { token },
        disableBc: true,
        shouldReconnect: (ev) => ![4001, 4003, 4004].includes(ev.code),
      })
      setCollab({ ydoc: localDoc, provider: localProvider })
    })

    return () => {
      cancelled = true
      setCollab(null)
      localProvider?.destroy()
      localDoc?.destroy()
    }
  }, [docId, doc])

  async function commitTitleRename() {
    if (!doc || doc.role === 'viewer') return
    const trimmed = titleInput.trim()
    if (!trimmed) {
      setTitleInput(doc.title)
      return
    }
    if (trimmed === doc.title) return

    try {
      const updated = await documentsApi.rename(doc.id, trimmed)
      setDoc((prev) => (prev ? { ...prev, title: updated.title, updated_at: updated.updated_at } : prev))
      setTitleInput(updated.title)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to rename document')
      setTitleInput(doc.title)
    }
  }

  async function handleExplicitSave() {
    if (!doc || doc.role === 'viewer') return
    setSavingExplicit(true)
    setSyncState('syncing')
    try {
      await documentsApi.save(doc.id)
      setSyncState('saved')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save document')
    } finally {
      setSavingExplicit(false)
    }
  }

  if (loading) {
    return (
      <main className="min-h-screen bg-slate-50 flex items-center justify-center text-slate-600">
        <Loader2 className="mr-2 h-5 w-5 animate-spin" aria-hidden="true" />
        Opening document...
      </main>
    )
  }

  if (error || !doc) {
    return (
      <main className="min-h-screen bg-slate-50 flex items-center justify-center p-6">
        <div className="max-w-md w-full rounded-2xl border border-slate-200 bg-white p-6 text-center shadow-sm">
          <h1 className="text-lg font-semibold text-slate-900">Unable to open document</h1>
          <p className="mt-2 text-sm text-slate-600">
            {error ?? 'This document does not exist or you do not have access.'}
          </p>
          <Link
            to="/"
            className="mt-5 inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            Back to dashboard
          </Link>
        </div>
      </main>
    )
  }

  const readOnly = doc.role === 'viewer'
  const userColor = pickCursorColor(user?.id ?? displayName)

  return (
    <div className="min-h-screen flex flex-col bg-slate-100">
      <header className="sticky top-0 z-20 border-b border-slate-200 bg-white px-4 py-2.5">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0 flex-1">
            <Link
              to="/"
              title="Back to documents"
              aria-label="Back to documents"
              className="rounded-lg p-2 text-slate-600 hover:bg-slate-100 hover:text-slate-900 shrink-0"
            >
              <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            </Link>

            <div className="min-w-0 flex-1 max-w-sm">
              <label htmlFor="doc-title-input" className="sr-only">
                Document title
              </label>
              <input
                id="doc-title-input"
                type="text"
                readOnly={readOnly}
                value={titleInput}
                onChange={(e) => setTitleInput(e.target.value)}
                onBlur={() => void commitTitleRename()}
                onKeyDown={(e) => {
                  if (e.nativeEvent.isComposing) return
                  if (e.key === 'Enter') {
                    e.currentTarget.blur()
                  } else if (e.key === 'Escape') {
                    setTitleInput(doc.title)
                    e.currentTarget.blur()
                  }
                }}
                className="w-full rounded-md border border-transparent px-2 py-1 text-base font-semibold text-slate-900 hover:border-slate-300 focus:border-blue-500 focus:bg-white focus:outline-none read-only:hover:border-transparent"
              />
            </div>

            <SyncBadge syncState={syncState} role={doc.role} />
          </div>

          <div className="flex items-center gap-2.5 shrink-0">
            {peers.length > 0 && (
              <div className="hidden sm:flex items-center -space-x-1.5 mr-1" aria-label="Active collaborators">
                {peers.slice(0, 5).map((peer) => (
                  <span
                    key={peer.clientId}
                    title={peer.name}
                    className="inline-flex h-7 w-7 items-center justify-center rounded-full border-2 border-white text-xs font-semibold text-white shadow-2xs"
                    style={{ backgroundColor: peer.color }}
                  >
                    {peer.name.slice(0, 1).toUpperCase()}
                  </span>
                ))}
              </div>
            )}

            {!readOnly && (
              <button
                type="button"
                disabled={savingExplicit}
                onClick={() => void handleExplicitSave()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
              >
                {savingExplicit ? (
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                ) : (
                  <Save className="h-4 w-4" aria-hidden="true" />
                )}
                <span className="hidden sm:inline">Save</span>
              </button>
            )}

            <button
              type="button"
              onClick={() => setShareOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3.5 py-1.5 text-sm font-medium text-white shadow-xs hover:bg-blue-700"
            >
              <Share2 className="h-4 w-4" aria-hidden="true" />
              Share
            </button>
          </div>
        </div>
      </header>

      {collab ? (
        <TipTapEditorSurface
          ydoc={collab.ydoc}
          provider={collab.provider}
          readOnly={readOnly}
          userName={displayName}
          userColor={userColor}
          onSyncStateChange={setSyncState}
          onPeersChange={setPeers}
        />
      ) : (
        <div className="flex-1 flex items-center justify-center text-slate-500">
          <Loader2 className="mr-2 h-5 w-5 animate-spin" aria-hidden="true" />
          Connecting to collaboration session...
        </div>
      )}

      <ShareModal
        docId={doc.id}
        docTitle={doc.title}
        callerRole={doc.role}
        open={shareOpen}
        onClose={() => setShareOpen(false)}
      />
    </div>
  )
}
