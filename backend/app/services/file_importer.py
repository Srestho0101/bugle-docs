"""Parse uploaded .txt, .md, and .docx files into TipTap-compatible pycrdt state."""

from __future__ import annotations

from dataclasses import dataclass, field
import io
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

import docx
from docx.opc.exceptions import PackageNotFoundError
from docx.text.hyperlink import Hyperlink
from docx.text.paragraph import Paragraph
from docx.text.run import Run
from fastapi import HTTPException, status
from markdown_it import MarkdownIt
from markdown_it.token import Token
from pycrdt import Doc, XmlElement, XmlFragment, XmlText

from app.realtime.room_manager import extract_preview_text

SUPPORTED_UPLOAD_EXTENSIONS = (".txt", ".md", ".docx")
MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB
_SAFE_LINK_PREFIXES = ("http://", "https://", "mailto:")
_MD_PARSER = MarkdownIt("commonmark").enable("strikethrough")


@dataclass
class _Span:
    text: str
    marks: dict[str, dict[str, str]] = field(default_factory=dict)


@dataclass
class _Node:
    tag: str
    attrs: dict[str, Any] = field(default_factory=dict)
    children: list[_Node | _Span] = field(default_factory=list)


@dataclass(frozen=True)
class ImportedDocument:
    """Result of converting an uploaded file into a collaborative Yjs document."""

    title: str
    ydoc_state: bytes
    content_preview: str


def _is_safe_href(href: str) -> bool:
    lowered = href.strip().lower()
    return lowered.startswith(_SAFE_LINK_PREFIXES)


def _derive_title(filename: str | None, title_override: str | None) -> str:
    if title_override and title_override.strip():
        return title_override.strip()[:255]
    if filename:
        stem = Path(filename).stem.strip()
        if stem:
            return stem[:255]
    return "Imported Document"


def _append_spans_to_element(el: XmlElement, spans: list[_Span]) -> None:
    non_empty = [span for span in spans if span.text]
    if not non_empty:
        return
    ytext = XmlText()
    el.children.append(ytext)
    offset = 0
    for span in non_empty:
        ytext.insert(offset, span.text, span.marks or None)
        offset += len(span.text)


def _append_nodes_to_parent(parent: XmlFragment | XmlElement, nodes: list[_Node]) -> None:
    for node in nodes:
        el = XmlElement(node.tag, node.attrs or None)
        parent.children.append(el)
        pending_spans: list[_Span] = []
        for child in node.children:
            if isinstance(child, _Span):
                pending_spans.append(child)
            else:
                if pending_spans:
                    _append_spans_to_element(el, pending_spans)
                    pending_spans.clear()
                _append_nodes_to_parent(el, [child])
        if pending_spans:
            _append_spans_to_element(el, pending_spans)


def _encode_nodes_to_ydoc(nodes: list[_Node]) -> tuple[bytes, str]:
    ydoc = Doc()
    frag = ydoc.get("default", type=XmlFragment)
    safe_nodes = nodes or [_Node(tag="paragraph")]
    _append_nodes_to_parent(frag, safe_nodes)
    return ydoc.get_update(), extract_preview_text(ydoc)


def _parse_txt(raw_bytes: bytes) -> list[_Node]:
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Text file must be valid UTF-8.",
        ) from exc

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    nodes: list[_Node] = []
    for line in lines:
        if line:
            nodes.append(_Node(tag="paragraph", children=[_Span(text=line)]))
        elif nodes:
            nodes.append(_Node(tag="paragraph"))

    while len(nodes) > 1 and not nodes[-1].children:
        nodes.pop()
    return nodes or [_Node(tag="paragraph")]


def _parse_md_inline(children: list[Token] | None) -> list[_Span | _Node]:
    if not children:
        return []

    out: list[_Span | _Node] = []
    mark_stack: list[tuple[str, dict[str, str]]] = []

    def current_marks() -> dict[str, dict[str, str]]:
        return {name: dict(attrs) for name, attrs in mark_stack}

    def pop_mark(name: str) -> None:
        for idx in range(len(mark_stack) - 1, -1, -1):
            if mark_stack[idx][0] == name:
                mark_stack.pop(idx)
                return

    for tok in children:
        if tok.type == "text":
            if tok.content:
                out.append(_Span(text=tok.content, marks=current_marks()))
        elif tok.type == "code_inline":
            if tok.content:
                marks = current_marks()
                marks["code"] = {}
                out.append(_Span(text=tok.content, marks=marks))
        elif tok.type == "softbreak":
            out.append(_Span(text=" ", marks=current_marks()))
        elif tok.type == "hardbreak":
            out.append(_Node(tag="hardBreak"))
        elif tok.type == "strong_open":
            mark_stack.append(("bold", {}))
        elif tok.type == "strong_close":
            pop_mark("bold")
        elif tok.type == "em_open":
            mark_stack.append(("italic", {}))
        elif tok.type == "em_close":
            pop_mark("italic")
        elif tok.type == "s_open":
            mark_stack.append(("strike", {}))
        elif tok.type == "s_close":
            pop_mark("strike")
        elif tok.type == "link_open":
            href = str(tok.attrs.get("href", "")).strip()
            if href and _is_safe_href(href):
                mark_stack.append(("link", {"href": href}))
            else:
                mark_stack.append(("__skip_link__", {}))
        elif tok.type == "link_close":
            if mark_stack and mark_stack[-1][0] == "__skip_link__":
                mark_stack.pop()
            else:
                pop_mark("link")
        elif tok.type == "image":
            alt = tok.content.strip() or "[image]"
            out.append(_Span(text=alt, marks=current_marks()))

    return out


def _parse_markdown(raw_bytes: bytes) -> list[_Node]:
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Markdown file must be valid UTF-8.",
        ) from exc

    tokens = _MD_PARSER.parse(text)
    root_nodes: list[_Node] = []
    container_stack: list[_Node] = []

    def append_node(node: _Node) -> None:
        if container_stack:
            container_stack[-1].children.append(node)
        else:
            root_nodes.append(node)

    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]

        if tok.type == "heading_open":
            level = min(int(tok.tag[1:]) if tok.tag.startswith("h") else 1, 3)
            children: list[_Span | _Node] = []
            if idx + 1 < len(tokens) and tokens[idx + 1].type == "inline":
                children = _parse_md_inline(tokens[idx + 1].children)
            append_node(_Node(tag="heading", attrs={"level": level}, children=children))
            idx += 3
            continue

        if tok.type == "paragraph_open":
            children = []
            if idx + 1 < len(tokens) and tokens[idx + 1].type == "inline":
                children = _parse_md_inline(tokens[idx + 1].children)
            append_node(_Node(tag="paragraph", children=children))
            idx += 3
            continue

        if tok.type == "bullet_list_open":
            node = _Node(tag="bulletList")
            append_node(node)
            container_stack.append(node)
        elif tok.type == "ordered_list_open":
            node = _Node(tag="orderedList")
            append_node(node)
            container_stack.append(node)
        elif tok.type == "list_item_open":
            node = _Node(tag="listItem")
            append_node(node)
            container_stack.append(node)
        elif tok.type == "blockquote_open":
            node = _Node(tag="blockquote")
            append_node(node)
            container_stack.append(node)
        elif tok.type in (
            "bullet_list_close",
            "ordered_list_close",
            "list_item_close",
            "blockquote_close",
        ):
            if container_stack:
                closed = container_stack.pop()
                if closed.tag in ("listItem", "blockquote") and not closed.children:
                    closed.children.append(_Node(tag="paragraph"))
        elif tok.type in ("fence", "code_block"):
            code_text = tok.content.rstrip("\n")
            children = [_Span(text=code_text)] if code_text else []
            append_node(_Node(tag="codeBlock", children=children))
        elif tok.type == "hr":
            append_node(_Node(tag="horizontalRule"))

        idx += 1

    return root_nodes or [_Node(tag="paragraph")]


def _run_marks(run: Run, extra_marks: dict[str, dict[str, str]] | None = None) -> dict[str, dict[str, str]]:
    marks: dict[str, dict[str, str]] = {}
    if run.bold:
        marks["bold"] = {}
    if run.italic:
        marks["italic"] = {}
    if run.underline:
        marks["underline"] = {}
    if extra_marks:
        marks.update(extra_marks)
    return marks


def _extract_docx_spans(paragraph: Paragraph) -> list[_Span]:
    spans: list[_Span] = []
    for item in paragraph.iter_inner_content():
        if isinstance(item, Run):
            if item.text:
                spans.append(_Span(text=item.text, marks=_run_marks(item)))
        elif isinstance(item, Hyperlink):
            extra: dict[str, dict[str, str]] | None = None
            address = (item.address or "").strip()
            if address and _is_safe_href(address):
                extra = {"link": {"href": address}}
            for run in item.runs:
                if run.text:
                    spans.append(_Span(text=run.text, marks=_run_marks(run, extra)))

    if not spans and paragraph.text:
        spans.append(_Span(text=paragraph.text))
    return spans


def _docx_heading_level(style_name: str) -> int | None:
    lowered = style_name.strip().lower()
    if lowered == "title" or lowered.startswith("heading 1"):
        return 1
    if lowered.startswith("heading 2") or lowered == "subtitle":
        return 2
    if lowered.startswith("heading "):
        return 3
    return None


def _docx_list_type(paragraph: Paragraph, style_name: str) -> str | None:
    lowered = style_name.strip().lower()
    if "list number" in lowered or "decimal" in lowered:
        return "orderedList"
    if "list bullet" in lowered or "list" in lowered:
        return "bulletList"
    p_pr = paragraph._p.pPr
    if p_pr is not None and p_pr.numPr is not None:
        return "bulletList"
    return None


def _parse_docx(raw_bytes: bytes) -> list[_Node]:
    try:
        document = docx.Document(io.BytesIO(raw_bytes))
    except (BadZipFile, PackageNotFoundError, ValueError, KeyError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not read .docx file. Make sure it is a valid Word document.",
        ) from exc

    nodes: list[_Node] = []
    active_list: _Node | None = None

    def flush_list() -> None:
        nonlocal active_list
        if active_list is not None:
            nodes.append(active_list)
            active_list = None

    for paragraph in document.paragraphs:
        style_name = paragraph.style.name if paragraph.style and paragraph.style.name else ""
        spans = _extract_docx_spans(paragraph)
        has_text = any(s.text for s in spans)

        list_tag = _docx_list_type(paragraph, style_name)
        if list_tag is not None:
            if not has_text:
                continue
            if active_list is None or active_list.tag != list_tag:
                flush_list()
                active_list = _Node(tag=list_tag)
            active_list.children.append(
                _Node(tag="listItem", children=[_Node(tag="paragraph", children=spans)])
            )
            continue

        flush_list()

        level = _docx_heading_level(style_name)
        if level is not None:
            if has_text:
                nodes.append(_Node(tag="heading", attrs={"level": level}, children=spans))
            continue

        if "quote" in style_name.lower() and has_text:
            nodes.append(
                _Node(tag="blockquote", children=[_Node(tag="paragraph", children=spans)])
            )
            continue

        if has_text:
            nodes.append(_Node(tag="paragraph", children=spans))
        elif nodes and nodes[-1].children:
            nodes.append(_Node(tag="paragraph"))

    flush_list()

    for table in document.tables:
        for row in table.rows:
            cells = [" ".join(cell.text.split()) for cell in row.cells]
            row_text = " | ".join(part for part in cells if part)
            if row_text:
                nodes.append(_Node(tag="paragraph", children=[_Span(text=row_text)]))

    while len(nodes) > 1 and not nodes[-1].children:
        nodes.pop()
    return nodes or [_Node(tag="paragraph")]


def import_uploaded_file(
    filename: str | None,
    raw_bytes: bytes,
    *,
    title_override: str | None = None,
) -> ImportedDocument:
    """Validate and convert an uploaded .txt, .md, or .docx file into Yjs doc state."""
    ext = Path(filename or "").suffix.lower()
    if ext not in SUPPORTED_UPLOAD_EXTENSIONS:
        supported = ", ".join(SUPPORTED_UPLOAD_EXTENSIONS)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type. Supported formats: {supported}.",
        )

    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="File exceeds the 5 MB upload limit.",
        )

    if ext == ".txt":
        nodes = _parse_txt(raw_bytes)
    elif ext == ".md":
        nodes = _parse_markdown(raw_bytes)
    else:
        nodes = _parse_docx(raw_bytes)

    ydoc_state, content_preview = _encode_nodes_to_ydoc(nodes)
    title = _derive_title(filename, title_override)
    return ImportedDocument(
        title=title,
        ydoc_state=ydoc_state,
        content_preview=content_preview,
    )
