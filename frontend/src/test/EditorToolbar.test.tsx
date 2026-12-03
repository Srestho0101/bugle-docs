import { useMemo } from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import Collaboration from '@tiptap/extension-collaboration'
import TextAlign from '@tiptap/extension-text-align'
import { EditorContent, useEditor } from '@tiptap/react'
import StarterKit from '@tiptap/starter-kit'
import { afterEach, describe, expect, it } from 'vitest'
import * as Y from 'yjs'
import { EditorToolbar } from '../components/EditorToolbar'

function TestHarness({ readOnly = false }: { readOnly?: boolean }) {
  const ydoc = useMemo(() => new Y.Doc(), [])
  const editor = useEditor({
    extensions: [
      StarterKit.configure({ undoRedo: false }),
      TextAlign.configure({ types: ['heading', 'paragraph'] }),
      Collaboration.configure({ document: ydoc }),
    ],
    editable: !readOnly,
  })

  return (
    <div>
      <EditorToolbar editor={editor} readOnly={readOnly} />
      <EditorContent editor={editor} />
    </div>
  )
}

describe('EditorToolbar', () => {
  afterEach(() => {
    cleanup()
  })

  it('toggles rich-text formatting states and disables controls in readOnly mode', () => {
    const { rerender } = render(<TestHarness readOnly={false} />)

    const boldBtn = screen.getByRole('button', { name: 'Bold' })
    expect(boldBtn).toHaveAttribute('aria-pressed', 'false')
    expect(boldBtn).not.toBeDisabled()

    fireEvent.click(boldBtn)
    expect(boldBtn).toHaveAttribute('aria-pressed', 'true')

    const styleSelect = screen.getByLabelText('Text style') as HTMLSelectElement
    fireEvent.change(styleSelect, { target: { value: 'h1' } })
    expect(styleSelect.value).toBe('h1')

    rerender(<TestHarness readOnly={true} />)
    expect(screen.getByRole('button', { name: 'Bold' })).toBeDisabled()
    expect(screen.getByLabelText('Text style')).toBeDisabled()
  })
})
