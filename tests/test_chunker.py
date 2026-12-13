from memory_engine.pipeline.chunker import MAX_CHARS, MIN_CHARS, chunk_markdown

BODY = "Sentence with enough words to pass the minimum size of a chunk. " * 4


def test_splits_at_headings_and_keeps_the_trail() -> None:
    text = f"# Doc\n\n{BODY}\n\n## First\n\n{BODY}\n\n### Deep\n\n{BODY}\n\n## Second\n\n{BODY}\n"
    chunks = chunk_markdown(text)
    assert [c.heading_trail for c in chunks] == ["Doc", "Doc > First", "Doc > First > Deep", "Doc > Second"]
    assert [c.ord for c in chunks] == [0, 1, 2, 3]
    lines = text.splitlines()
    for c in chunks:
        assert lines[c.line_start - 1].startswith("#")
        assert c.text == "\n".join(lines[c.line_start - 1:c.line_end])


def test_heading_inside_a_code_fence_is_not_a_heading() -> None:
    text = f"# Doc\n\n{BODY}\n\n```sh\n# not a heading\n## neither\n```\n\n## Real\n\n{BODY}\n"
    assert [c.heading_trail for c in chunk_markdown(text)] == ["Doc", "Doc > Real"]


def test_small_section_merges_into_the_next() -> None:
    text = f"# Doc\n\nShort intro.\n\n## Section\n\n{BODY}\n"
    chunks = chunk_markdown(text)
    assert len(chunks) == 1
    assert chunks[0].line_start == 1
    assert chunks[0].heading_trail == "Doc > Section"
    assert "Short intro." in chunks[0].text


def test_small_last_section_merges_into_the_previous() -> None:
    text = f"# Doc\n\n{BODY}\n\n## Tail\n\nTiny.\n"
    chunks = chunk_markdown(text)
    assert len(chunks) == 1 and chunks[0].text.endswith("Tiny.")


def test_long_section_splits_at_h4_then_at_blank_lines() -> None:
    paragraph = "Paragraph of a long section, repeated to grow. " * 12  # ~560 characters
    part_b = "\n\n".join([paragraph] * 6)  # ~3 400 characters: must split at blank lines
    text = f"## Big\n\n{paragraph}\n\n#### Part A\n\n{paragraph}\n\n#### Part B\n\n{part_b}\n"
    chunks = chunk_markdown(text)
    trails = [c.heading_trail for c in chunks]
    assert trails[0] == "Big" and trails[1] == "Big > Part A"
    assert trails.count("Big > Part B") >= 2
    assert all(len(c.text) <= MAX_CHARS for c in chunks)
    assert all(len(c.text) >= MIN_CHARS for c in chunks)
    # nothing lost, nothing repeated
    assert sum(c.text.count("Paragraph of a long section") for c in chunks) == 12 * 8


def test_paragraph_over_the_limit_splits_at_lines() -> None:
    table = "\n".join(f"| row {n} | {'x' * 60} |" for n in range(80))
    chunks = chunk_markdown(f"## Table\n\n{table}\n")
    assert len(chunks) > 1 and all(len(c.text) <= MAX_CHARS for c in chunks)
    assert chunks[0].line_start == 1 and chunks[-1].line_end == 82


def test_empty_and_headingless_text() -> None:
    assert chunk_markdown("  \n\n") == []
    chunks = chunk_markdown("just a line\n")
    assert len(chunks) == 1 and chunks[0].heading_trail == "" and chunks[0].line_start == 1


def test_identifiers_and_hash_are_attached() -> None:
    chunk = chunk_markdown(f"## Jobs\n\nThe `LoanScheduler` calls renew_loan twice: renew_loan. {BODY}\n")[0]
    assert dict(chunk.identifiers) == {"loanscheduler": 1, "renew_loan": 2}
    assert len(chunk.text_hash) == 64
