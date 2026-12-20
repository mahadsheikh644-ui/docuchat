import pytest

from app.ingest import UnsupportedFile, chunk_text, extract_text


def test_extracts_markdown_and_normalises_whitespace():
    text = extract_text("faq.md", b"# FAQ\r\n\r\n\r\n\r\nOpen   daily.\x00")
    assert text == "# FAQ\n\nOpen daily."


@pytest.mark.parametrize("name", ["photo.jpg", "sheet.xlsx", "noext"])
def test_rejects_unsupported_types(name):
    with pytest.raises(UnsupportedFile, match="supported"):
        extract_text(name, b"data")


def test_rejects_empty_files():
    with pytest.raises(UnsupportedFile, match="no text"):
        extract_text("empty.txt", b"   \n  ")


def test_rejects_broken_pdf():
    with pytest.raises(UnsupportedFile, match="could not read"):
        extract_text("broken.pdf", b"not really a pdf")


def test_short_text_is_one_chunk():
    chunks = chunk_text("Hello there.\n\nSecond paragraph.", size=900)
    assert len(chunks) == 1
    assert "Second paragraph." in chunks[0].text


def test_chunks_stay_near_the_size_limit_and_keep_all_text():
    paragraphs = [f"Paragraph {i} " + "word " * 40 for i in range(30)]
    chunks = chunk_text("\n\n".join(paragraphs), size=500, overlap=80)
    assert len(chunks) > 5
    assert all(len(c.text) <= 500 + 80 + 10 for c in chunks)
    joined = " ".join(c.text for c in chunks)
    for i in range(30):
        assert f"Paragraph {i} " in joined
    assert [c.index for c in chunks] == list(range(len(chunks)))


def test_chunks_overlap_so_boundary_answers_are_found():
    paragraphs = [f"Sentence number {i} is here." for i in range(60)]
    chunks = chunk_text("\n\n".join(paragraphs), size=300, overlap=60)
    for first, second in zip(chunks, chunks[1:]):
        tail_words = first.text.split()[-3:]
        assert " ".join(tail_words) in second.text


def test_each_chunk_knows_its_section_heading():
    text = "# Prices\n\n## Whitening\n\n" + ("Lots of detail. " * 80) + "\n\nPrice: PKR 25,000."
    chunks = chunk_text(text, size=400, overlap=50)
    last = chunks[-1]
    assert "PKR 25,000" in last.text
    assert last.text.startswith("[Whitening]")


def test_very_long_paragraph_without_sentences_is_cut():
    chunks = chunk_text("x" * 2500, size=1000, overlap=0)
    assert [len(c.text) for c in chunks] == [1000, 1000, 500]
