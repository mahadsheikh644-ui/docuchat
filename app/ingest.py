"""Turn uploaded files into plain text, then into overlapping chunks small enough to search."""

import io
import re
from dataclasses import dataclass

from pypdf import PdfReader

SUPPORTED_TYPES = (".pdf", ".txt", ".md")


class UnsupportedFile(ValueError):
    pass


def extract_text(filename: str, data: bytes) -> str:
    name = filename.lower()
    if name.endswith(".pdf"):
        try:
            reader = PdfReader(io.BytesIO(data))
            pages = [page.extract_text() or "" for page in reader.pages]
        except Exception as exc:  # pypdf raises many different errors for broken files
            raise UnsupportedFile(f"{filename}: could not read this PDF ({exc})") from exc
        text = "\n\n".join(pages)
    elif name.endswith((".txt", ".md")):
        text = data.decode("utf-8", errors="replace")
    else:
        raise UnsupportedFile(f"{filename}: only {', '.join(SUPPORTED_TYPES)} files are supported")
    text = text.replace("\r\n", "\n").replace("\x00", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    if not text.strip():
        raise UnsupportedFile(
            f"{filename}: no text found. Scanned PDFs (photos of pages) need OCR first."
        )
    return text.strip()


@dataclass
class Chunk:
    index: int
    text: str


def _split_long(paragraph: str, size: int) -> list[str]:
    """Split one very long paragraph at sentence ends, or hard-cut if it has none."""
    sentences = re.split(r"(?<=[.!?])\s+", paragraph)
    parts, current = [], ""
    for sentence in sentences:
        while len(sentence) > size:
            if current:
                parts.append(current)
                current = ""
            parts.append(sentence[:size])
            sentence = sentence[size:]
        if len(current) + len(sentence) + 1 > size and current:
            parts.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        parts.append(current)
    return parts


def chunk_text(text: str, size: int = 900, overlap: int = 150) -> list[Chunk]:
    """Group paragraphs into chunks of about `size` characters.

    Each chunk starts with the most recent Markdown heading, so a chunk like "Price: 5000"
    still says which service it is about. Consecutive chunks share `overlap` characters so an
    answer that straddles a boundary is still found.
    """
    paragraphs: list[tuple[str, str, bool]] = []  # (heading, paragraph, starts a new section)
    heading = ""
    for block in re.split(r"\n\s*\n", text):
        block = block.strip()
        if not block:
            continue
        first_line = block.splitlines()[0]
        is_heading = first_line.startswith("#")
        if is_heading:
            heading = first_line.lstrip("#").strip()
        for i, part in enumerate(_split_long(block, size) if len(block) > size else [block]):
            paragraphs.append((heading, part, is_heading and i == 0))

    chunks: list[Chunk] = []
    current, current_heading = "", ""
    for para_heading, para, new_section in paragraphs:
        # A new section starts a new chunk (unless the current one is still tiny), so each
        # chunk is about one topic and searches find exactly the right section.
        section_break = new_section and len(current) > size * 0.25
        if current and (section_break or len(current) + len(para) + 2 > size):
            chunks.append(Chunk(len(chunks), _with_heading(current_heading, current)))
            tail = current[-overlap:] if overlap else ""
            # Start the overlap at a word boundary.
            tail = tail[tail.find(" ") + 1 :] if " " in tail else tail
            same_section = para_heading == current_heading and not section_break
            current = f"{tail}\n\n{para}" if tail and same_section else para
            current_heading = para_heading
        else:
            if not current:
                current_heading = para_heading
            current = f"{current}\n\n{para}" if current else para
    if current:
        chunks.append(Chunk(len(chunks), _with_heading(current_heading, current)))
    return chunks


def _with_heading(heading: str, text: str) -> str:
    if heading and not text.lstrip("# ").startswith(heading):
        return f"[{heading}]\n{text}"
    return text
