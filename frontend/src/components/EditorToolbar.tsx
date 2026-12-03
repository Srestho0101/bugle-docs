import { useState, type FormEvent } from 'react'
import { useEditorState, type Editor } from '@tiptap/react'
import {
  AlignCenter,
  AlignLeft,
  AlignRight,
  Bold,
  Code,
  Italic,
  Link2,
  Link2Off,
  List,
  ListOrdered,
  Quote,
  Redo2,
  Strikethrough,
  Underline,
  Undo2,
} from 'lucide-react'

interface EditorToolbarProps {
  editor: Editor | null
  readOnly: boolean
}

function ToolbarButton({
  active = false,
  disabled = false,
  label,
  onClick,
  children,
}: {
  active?: boolean
  disabled?: boolean
  label: string
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      aria-pressed={active}
      disabled={disabled}
      onClick={onClick}
      className={`inline-flex h-8 w-8 items-center justify-center rounded-md text-sm transition ${
        active
          ? 'bg-blue-100 text-blue-700'
          : 'text-slate-700 hover:bg-slate-100'
      } disabled:cursor-not-allowed disabled:opacity-40`}
    >
      {children}
    </button>
  )
}

export function EditorToolbar({ editor, readOnly }: EditorToolbarProps) {
  const [linkOpen, setLinkOpen] = useState(false)
  const [linkUrl, setLinkUrl] = useState('')

  const state = useEditorState({
    editor,
    selector: ({ editor: ed }) => {
      if (!ed) {
        return {
          canUndo: false,
          canRedo: false,
          heading: 'paragraph',
          bold: false,
          italic: false,
          underline: false,
          strike: false,
          code: false,
          bulletList: false,
          orderedList: false,
          blockquote: false,
          link: false,
          alignLeft: true,
          alignCenter: false,
          alignRight: false,
          currentLinkHref: '',
        }
      }
      let heading = 'paragraph'
      if (ed.isActive('heading', { level: 1 })) heading = 'h1'
      else if (ed.isActive('heading', { level: 2 })) heading = 'h2'
      else if (ed.isActive('heading', { level: 3 })) heading = 'h3'

      const can = ed.can() as { undo?: () => boolean; redo?: () => boolean }

      return {
        canUndo: typeof can.undo === 'function' ? can.undo() : false,
        canRedo: typeof can.redo === 'function' ? can.redo() : false,
        heading,
        bold: ed.isActive('bold'),
        italic: ed.isActive('italic'),
        underline: ed.isActive('underline'),
        strike: ed.isActive('strike'),
        code: ed.isActive('code'),
        bulletList: ed.isActive('bulletList'),
        orderedList: ed.isActive('orderedList'),
        blockquote: ed.isActive('blockquote'),
        link: ed.isActive('link'),
        alignLeft: ed.isActive({ textAlign: 'left' }),
        alignCenter: ed.isActive({ textAlign: 'center' }),
        alignRight: ed.isActive({ textAlign: 'right' }),
        currentLinkHref: (ed.getAttributes('link').href as string | undefined) ?? '',
      }
    },
  })

  if (!editor) return null
  const activeState = state ?? {
    canUndo: false,
    canRedo: false,
    heading: 'paragraph',
    bold: false,
    italic: false,
    underline: false,
    strike: false,
    code: false,
    bulletList: false,
    orderedList: false,
    blockquote: false,
    link: false,
    alignLeft: true,
    alignCenter: false,
    alignRight: false,
    currentLinkHref: '',
  }

  function handleHeadingChange(value: string) {
    if (!editor || readOnly) return
    const chain = editor.chain().focus()
    if (value === 'paragraph') chain.setParagraph().run()
    else if (value === 'h1') chain.toggleHeading({ level: 1 }).run()
    else if (value === 'h2') chain.toggleHeading({ level: 2 }).run()
    else if (value === 'h3') chain.toggleHeading({ level: 3 }).run()
  }

  function toggleLinkBar() {
    if (readOnly) return
    if (!linkOpen) {
      setLinkUrl(activeState.currentLinkHref || 'https://')
    }
    setLinkOpen((prev) => !prev)
  }

  function applyLink(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!editor || readOnly) return
    const trimmed = linkUrl.trim()
    if (!trimmed) {
      editor.chain().focus().unsetLink().run()
    } else {
      editor.chain().focus().extendMarkRange('link').setLink({ href: trimmed }).run()
    }
    setLinkOpen(false)
  }

  return (
    <div className="border-b border-slate-200 bg-slate-50/90 px-4 py-1.5">
      <div
        role="toolbar"
        aria-label="Formatting options"
        className="mx-auto flex max-w-4xl flex-wrap items-center gap-1"
      >
        <ToolbarButton
          label="Undo"
          disabled={readOnly || !activeState.canUndo}
          onClick={() => editor.chain().focus().undo().run()}
        >
          <Undo2 className="h-4 w-4" aria-hidden="true" />
        </ToolbarButton>
        <ToolbarButton
          label="Redo"
          disabled={readOnly || !activeState.canRedo}
          onClick={() => editor.chain().focus().redo().run()}
        >
          <Redo2 className="h-4 w-4" aria-hidden="true" />
        </ToolbarButton>

        <span className="mx-1 h-5 w-px bg-slate-300" aria-hidden="true" />

        <label htmlFor="toolbar-heading-select" className="sr-only">
          Text style
        </label>
        <select
          id="toolbar-heading-select"
          disabled={readOnly}
          value={activeState.heading}
          onChange={(e) => handleHeadingChange(e.target.value)}
          className="h-8 rounded-md border border-slate-200 bg-white px-2 text-xs font-medium text-slate-700 focus:border-blue-500 focus:outline-none disabled:opacity-50"
        >
          <option value="paragraph">Normal text</option>
          <option value="h1">Heading 1</option>
          <option value="h2">Heading 2</option>
          <option value="h3">Heading 3</option>
        </select>

        <span className="mx-1 h-5 w-px bg-slate-300" aria-hidden="true" />

        <ToolbarButton
          label="Bold"
          active={activeState.bold}
          disabled={readOnly}
          onClick={() => editor.chain().focus().toggleBold().run()}
        >
          <Bold className="h-4 w-4" aria-hidden="true" />
        </ToolbarButton>
        <ToolbarButton
          label="Italic"
          active={activeState.italic}
          disabled={readOnly}
          onClick={() => editor.chain().focus().toggleItalic().run()}
        >
          <Italic className="h-4 w-4" aria-hidden="true" />
        </ToolbarButton>
        <ToolbarButton
          label="Underline"
          active={activeState.underline}
          disabled={readOnly}
          onClick={() => editor.chain().focus().toggleUnderline().run()}
        >
          <Underline className="h-4 w-4" aria-hidden="true" />
        </ToolbarButton>
        <ToolbarButton
          label="Strikethrough"
          active={activeState.strike}
          disabled={readOnly}
          onClick={() => editor.chain().focus().toggleStrike().run()}
        >
          <Strikethrough className="h-4 w-4" aria-hidden="true" />
        </ToolbarButton>
        <ToolbarButton
          label="Inline code"
          active={activeState.code}
          disabled={readOnly}
          onClick={() => editor.chain().focus().toggleCode().run()}
        >
          <Code className="h-4 w-4" aria-hidden="true" />
        </ToolbarButton>

        <span className="mx-1 h-5 w-px bg-slate-300" aria-hidden="true" />

        <ToolbarButton
          label="Bullet list"
          active={activeState.bulletList}
          disabled={readOnly}
          onClick={() => editor.chain().focus().toggleBulletList().run()}
        >
          <List className="h-4 w-4" aria-hidden="true" />
        </ToolbarButton>
        <ToolbarButton
          label="Numbered list"
          active={activeState.orderedList}
          disabled={readOnly}
          onClick={() => editor.chain().focus().toggleOrderedList().run()}
        >
          <ListOrdered className="h-4 w-4" aria-hidden="true" />
        </ToolbarButton>
        <ToolbarButton
          label="Blockquote"
          active={activeState.blockquote}
          disabled={readOnly}
          onClick={() => editor.chain().focus().toggleBlockquote().run()}
        >
          <Quote className="h-4 w-4" aria-hidden="true" />
        </ToolbarButton>

        <span className="mx-1 h-5 w-px bg-slate-300" aria-hidden="true" />

        <ToolbarButton
          label="Align left"
          active={activeState.alignLeft}
          disabled={readOnly}
          onClick={() => editor.chain().focus().setTextAlign('left').run()}
        >
          <AlignLeft className="h-4 w-4" aria-hidden="true" />
        </ToolbarButton>
        <ToolbarButton
          label="Align center"
          active={activeState.alignCenter}
          disabled={readOnly}
          onClick={() => editor.chain().focus().setTextAlign('center').run()}
        >
          <AlignCenter className="h-4 w-4" aria-hidden="true" />
        </ToolbarButton>
        <ToolbarButton
          label="Align right"
          active={activeState.alignRight}
          disabled={readOnly}
          onClick={() => editor.chain().focus().setTextAlign('right').run()}
        >
          <AlignRight className="h-4 w-4" aria-hidden="true" />
        </ToolbarButton>

        <span className="mx-1 h-5 w-px bg-slate-300" aria-hidden="true" />

        <ToolbarButton
          label="Add or edit link"
          active={activeState.link || linkOpen}
          disabled={readOnly}
          onClick={toggleLinkBar}
        >
          <Link2 className="h-4 w-4" aria-hidden="true" />
        </ToolbarButton>
        {activeState.link && (
          <ToolbarButton
            label="Remove link"
            disabled={readOnly}
            onClick={() => {
              editor.chain().focus().unsetLink().run()
              setLinkOpen(false)
            }}
          >
            <Link2Off className="h-4 w-4" aria-hidden="true" />
          </ToolbarButton>
        )}
      </div>

      {linkOpen && !readOnly && (
        <form
          onSubmit={applyLink}
          className="mx-auto mt-2 flex max-w-4xl items-center gap-2 border-t border-slate-200 pt-2"
        >
          <label htmlFor="toolbar-link-url" className="text-xs font-medium text-slate-600">
            Link URL
          </label>
          <input
            id="toolbar-link-url"
            type="url"
            autoFocus
            value={linkUrl}
            onChange={(e) => setLinkUrl(e.target.value)}
            placeholder="https://example.com"
            className="flex-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs text-slate-900 focus:border-blue-500 focus:outline-none"
          />
          <button
            type="submit"
            className="rounded-md bg-blue-600 px-3 py-1 text-xs font-medium text-white hover:bg-blue-700"
          >
            Apply
          </button>
          <button
            type="button"
            onClick={() => setLinkOpen(false)}
            className="rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-600 hover:bg-slate-100"
          >
            Cancel
          </button>
        </form>
      )}
    </div>
  )
}
