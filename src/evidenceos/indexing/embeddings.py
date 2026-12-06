from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, cast

from evidenceos.persistence.vector import EMBEDDING_DIMENSION

BGE_MODEL_ID = "BAAI/bge-base-en-v1.5"
BGE_REVISION = "a5beb1e3e68b9ab74eb54cfd186867f64f240e1a"
BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "


class TransientEmbeddingError(RuntimeError):
    """A bounded-retry provider or local resource failure."""


@dataclass(frozen=True)
class EmbeddingDescription:
    provider: str
    model_id: str
    revision: str
    dimension: int
    maximum_tokens: int
    pooling: str
    normalized: bool
    query_instruction: str
    document_prefix: str | None


class EmbeddingProvider(Protocol):
    def describe(self) -> EmbeddingDescription: ...
    def count_tokens(self, text: str) -> int: ...
    def count(self, text: str) -> int: ...
    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


def validate_embedding(vector: Sequence[float], *, normalized: bool = True) -> None:
    if len(vector) != EMBEDDING_DIMENSION:
        raise ValueError(f"expected {EMBEDDING_DIMENSION} embedding dimensions")
    if not all(math.isfinite(value) for value in vector):
        raise ValueError("embedding contains non-finite values")
    norm = math.sqrt(sum(value * value for value in vector))
    if normalized and not math.isclose(norm, 1.0, abs_tol=1e-4):
        raise ValueError("embedding is not unit normalized")


class DeterministicEmbeddingProvider:
    """Non-semantic provider for deterministic tests; never a quality benchmark."""

    def describe(self) -> EmbeddingDescription:
        return EmbeddingDescription(
            "deterministic-test",
            "sha256-projection",
            "1",
            EMBEDDING_DIMENSION,
            512,
            "hash projection",
            True,
            "",
            None,
        )

    def count_tokens(self, text: str) -> int:
        return len(text.split())

    def count(self, text: str) -> int:
        return self.count_tokens(text)

    def _embed(self, text: str) -> list[float]:
        values = []
        for index in range(EMBEDDING_DIMENSION):
            digest = hashlib.sha256(f"{index}:{text}".encode()).digest()
            values.append((int.from_bytes(digest[:4], "big") / 2**31) - 1.0)
        norm = math.sqrt(sum(value * value for value in values))
        result = [value / norm for value in values]
        validate_embedding(result)
        return result

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


class BGEEmbeddingProvider:
    def __init__(self, model_path: str | None = None) -> None:
        from sentence_transformers import SentenceTransformer

        source = model_path or BGE_MODEL_ID
        self.model = (
            SentenceTransformer(source, device="cpu", revision=BGE_REVISION)
            if model_path is None
            else SentenceTransformer(source, device="cpu")
        )
        self.tokenizer = self.model.tokenizer

    def describe(self) -> EmbeddingDescription:
        return EmbeddingDescription(
            "sentence-transformers",
            BGE_MODEL_ID,
            BGE_REVISION,
            EMBEDDING_DIMENSION,
            512,
            "CLS (model-configured)",
            True,
            BGE_QUERY_INSTRUCTION,
            None,
        )

    def count_tokens(self, text: str) -> int:
        return len(self.tokenizer.encode(text, add_special_tokens=True))

    def count(self, text: str) -> int:
        return self.count_tokens(text)

    def _encode(self, texts: Sequence[str]) -> list[list[float]]:
        raw = self.model.encode(list(texts), normalize_embeddings=True, convert_to_numpy=True)
        result = cast(list[list[float]], raw.tolist())
        for vector in result:
            validate_embedding(vector)
        return result

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return self._encode(texts)

    def embed_query(self, text: str) -> list[float]:
        return self._encode([BGE_QUERY_INSTRUCTION + text])[0]


class LazyBGEEmbeddingProvider:
    """Defers the CPU/model allocation until the first dense request."""

    def __init__(self, model_path: str | None = None) -> None:
        self.model_path = model_path
        self._delegate: BGEEmbeddingProvider | None = None

    def _get(self) -> BGEEmbeddingProvider:
        if self._delegate is None:
            self._delegate = BGEEmbeddingProvider(self.model_path)
        return self._delegate

    def describe(self) -> EmbeddingDescription:
        return EmbeddingDescription(
            "sentence-transformers",
            BGE_MODEL_ID,
            BGE_REVISION,
            EMBEDDING_DIMENSION,
            512,
            "CLS (model-configured)",
            True,
            BGE_QUERY_INSTRUCTION,
            None,
        )

    def count_tokens(self, text: str) -> int:
        return self._get().count_tokens(text)

    def count(self, text: str) -> int:
        return self.count_tokens(text)

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return self._get().embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        return self._get().embed_query(text)
