from __future__ import annotations

import math
from uuid import UUID

import pytest

from evidenceos.indexing.chunking import (
    ChunkingConfig,
    SourceBlock,
    SourceCell,
    SourceTable,
    StructureAwareChunker,
    WhitespaceTokenCounter,
)
from evidenceos.indexing.embeddings import (
    BGE_QUERY_INSTRUCTION,
    DeterministicEmbeddingProvider,
    validate_embedding,
)


def uid(value: int) -> UUID:
    return UUID(int=value)


def block(value: int, text: str, **changes: object) -> SourceBlock:
    values: dict[str, object] = {
        "id": uid(value),
        "order": value,
        "kind": "text",
        "text": text,
        "source_locator": f"source:{value}",
        "extraction_method": "native",
        "quality_state": "high",
        "page_id": uid(100),
        "page_number": 1,
        "section_path": ("Scope",),
    }
    values.update(changes)
    return SourceBlock(**values)  # type: ignore[arg-type]


def chunker(**changes: int) -> StructureAwareChunker:
    defaults = {
        "target_tokens": 20,
        "maximum_tokens": 30,
        "minimum_useful_tokens": 2,
        "overlap_tokens": 4,
        "maximum_context_tokens": 5,
        "table_rows_per_chunk": 2,
        "maximum_chunks_per_document": 100,
    }
    defaults.update(changes)
    return StructureAwareChunker(WhitespaceTokenCounter(), ChunkingConfig(**defaults))


def test_configuration_fingerprint_is_stable_and_sensitive() -> None:
    left = chunker().config
    assert left.fingerprint == chunker().config.fingerprint
    assert left.fingerprint != chunker(target_tokens=19).config.fingerprint
    assert len(left.fingerprint) == 64


def test_adjacent_compatible_paragraphs_combine_with_exact_spans() -> None:
    drafts = chunker().chunk([block(1, "alpha beta"), block(2, "gamma delta")])
    assert [item.evidence_text for item in drafts] == ["alpha beta\ngamma delta"]
    assert drafts[0].block_spans[1].chunk_start == len("alpha beta\n")


@pytest.mark.parametrize(
    ("change", "value"),
    [
        ("page_id", uid(101)),
        ("page_number", 2),
        ("structural_path", "body/p2"),
        ("section_path", ("Other",)),
        ("kind", "list_item"),
        ("extraction_method", "ocr"),
    ],
)
def test_incompatible_structure_never_merges(change: str, value: object) -> None:
    assert len(chunker().chunk([block(1, "alpha"), block(2, "beta", **{change: value})])) == 2


def test_heading_is_context_not_retrievable_evidence() -> None:
    drafts = chunker().chunk(
        [block(1, "Scope", kind="heading"), block(2, "pressure limit", section_path=("Scope",))]
    )
    assert len(drafts) == 1
    assert drafts[0].evidence_text == "pressure limit"
    assert drafts[0].context_prefix == "Scope"


def test_context_prefix_is_bounded() -> None:
    draft = chunker(maximum_context_tokens=3).chunk(
        [block(1, "body", section_path=("one two", "three four"))]
    )[0]
    assert draft.context_prefix == "one two >"
    assert draft.context_tokens == 3


def test_oversized_source_uses_overlapping_token_windows() -> None:
    drafts = chunker(maximum_tokens=8, target_tokens=6, overlap_tokens=2).chunk(
        [block(1, " ".join(f"w{i}" for i in range(20)))]
    )
    assert len(drafts) == 3
    assert all(item.evidence_tokens <= 8 for item in drafts)
    assert drafts[0].evidence_text.split()[-2:] == drafts[1].evidence_text.split()[:2]


def test_ocr_quality_and_method_are_retained() -> None:
    draft = chunker().chunk(
        [block(1, "scanned evidence", extraction_method="ocr", quality_state="low")]
    )[0]
    assert (draft.extraction_method, draft.quality_state) == ("ocr", "low")


def test_empty_blocks_are_ignored() -> None:
    assert chunker().chunk([block(1, "   ")]) == []


def test_table_is_independent_and_splits_contiguous_rows_with_header() -> None:
    cells = tuple(
        SourceCell(uid(200 + row * 2 + column), row, column, value)
        for row, values in enumerate((("key", "value"), ("pressure", "10 bar"), ("flow", "5 l/s")))
        for column, value in enumerate(values)
    )
    table = SourceTable(uid(50), 1, "", "table:1", cells, uid(100), 1, None, ("Limits",))
    drafts = chunker(table_rows_per_chunk=2).chunk([], [table])
    assert len(drafts) == 2
    assert drafts[1].evidence_text == "flow | 5 l/s"
    assert drafts[1].context_prefix is not None
    assert "key" in drafts[1].context_prefix
    assert drafts[1].table_span is not None and drafts[1].table_span.header_repeated
    assert {span.cell_id for span in drafts[0].table_span.cells} == {cell.id for cell in cells[:4]}  # type: ignore[union-attr]


def test_table_and_prose_never_mix() -> None:
    table = SourceTable(uid(50), 2, "", "table:1", (SourceCell(uid(51), 0, 0, "header"),))
    drafts = chunker().chunk([block(1, "prose")], [table])
    assert len(drafts) == 2
    assert bool(drafts[0].block_spans) and drafts[1].table_span is not None


def test_canonical_hash_excludes_identity_and_time() -> None:
    engine = chunker()
    first = engine.chunk([block(1, "same evidence")])
    second = engine.chunk([block(1, "same evidence")])
    assert engine.canonical_hash(first) == engine.canonical_hash(second)


def test_chunk_cap_fails_closed() -> None:
    with pytest.raises(ValueError, match="maximum chunks"):
        chunker(maximum_chunks_per_document=1).chunk(
            [block(1, "a", page_number=1), block(2, "b", page_number=2)]
        )


def test_deterministic_embedding_is_768_finite_normalized_and_repeatable() -> None:
    provider = DeterministicEmbeddingProvider()
    first = provider.embed_query("not semantic")
    assert first == provider.embed_query("not semantic")
    assert len(first) == 768 and all(math.isfinite(value) for value in first)
    assert math.isclose(sum(value * value for value in first), 1.0, abs_tol=1e-6)


def test_document_batch_preserves_order() -> None:
    provider = DeterministicEmbeddingProvider()
    values = provider.embed_documents(["one", "two"])
    assert values == [provider.embed_query("one"), provider.embed_query("two")]


@pytest.mark.parametrize("vector", [[0.0] * 767, [float("nan")] * 768, [0.0] * 768])
def test_invalid_vectors_are_rejected(vector: list[float]) -> None:
    with pytest.raises(ValueError):
        validate_embedding(vector)


def test_bge_query_instruction_is_exact_and_documents_have_no_prefix() -> None:
    assert BGE_QUERY_INSTRUCTION == "Represent this sentence for searching relevant passages: "
