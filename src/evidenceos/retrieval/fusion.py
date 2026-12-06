from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


class RankedCandidate(Protocol):
    @property
    def chunk_id(self) -> UUID: ...


@dataclass(frozen=True)
class RRFConfig:
    rank_constant: int = 60
    lexical_weight: float = 1.0
    dense_weight: float = 1.0
    lexical_depth: int = 10
    dense_depth: int = 10
    maximum_union: int = 50

    def __post_init__(self) -> None:
        if not 1 <= self.rank_constant <= 1000:
            raise ValueError("rank_constant must be between 1 and 1000")
        for name, value in (
            ("lexical_weight", self.lexical_weight),
            ("dense_weight", self.dense_weight),
        ):
            if not math.isfinite(value) or value <= 0 or value > 100:
                raise ValueError(f"{name} must be finite and between 0 and 100")
        for name, value in (
            ("lexical_depth", self.lexical_depth),
            ("dense_depth", self.dense_depth),
            ("maximum_union", self.maximum_union),
        ):
            if not 1 <= value <= 200:
                raise ValueError(f"{name} must be between 1 and 200")


@dataclass(frozen=True)
class FusedCandidate:
    candidate: RankedCandidate
    lexical_rank: int | None
    dense_rank: int | None
    lexical_contribution: float
    dense_contribution: float
    fused_score: float
    fused_rank: int


def reciprocal_rank_fusion[CandidateT: RankedCandidate](
    lexical: list[CandidateT],
    dense: list[CandidateT],
    config: RRFConfig,
) -> list[FusedCandidate]:
    lexical_unique = _unique(lexical[: config.lexical_depth])
    dense_unique = _unique(dense[: config.dense_depth])
    lexical_ranks = {item.chunk_id: rank for rank, item in enumerate(lexical_unique, 1)}
    dense_ranks = {item.chunk_id: rank for rank, item in enumerate(dense_unique, 1)}
    candidates: dict[UUID, RankedCandidate] = {item.chunk_id: item for item in lexical_unique}
    candidates.update({item.chunk_id: item for item in dense_unique})
    scored: list[tuple[float, int, int, str, RankedCandidate, float, float]] = []
    missing_rank = config.maximum_union + config.lexical_depth + config.dense_depth + 1
    for chunk_id, candidate in candidates.items():
        lexical_rank = lexical_ranks.get(chunk_id)
        dense_rank = dense_ranks.get(chunk_id)
        lexical_part = (
            config.lexical_weight / (config.rank_constant + lexical_rank)
            if lexical_rank is not None
            else 0.0
        )
        dense_part = (
            config.dense_weight / (config.rank_constant + dense_rank)
            if dense_rank is not None
            else 0.0
        )
        scored.append(
            (
                lexical_part + dense_part,
                lexical_rank or missing_rank,
                dense_rank or missing_rank,
                str(chunk_id),
                candidate,
                lexical_part,
                dense_part,
            )
        )
    scored.sort(key=lambda item: (-item[0], item[1], item[2], item[3]))
    return [
        FusedCandidate(
            candidate=item[4],
            lexical_rank=lexical_ranks.get(item[4].chunk_id),
            dense_rank=dense_ranks.get(item[4].chunk_id),
            lexical_contribution=item[5],
            dense_contribution=item[6],
            fused_score=item[0],
            fused_rank=rank,
        )
        for rank, item in enumerate(scored[: config.maximum_union], 1)
    ]


def _unique[CandidateT: RankedCandidate](items: list[CandidateT]) -> list[CandidateT]:
    seen: set[UUID] = set()
    result: list[CandidateT] = []
    for item in items:
        if item.chunk_id not in seen:
            seen.add(item.chunk_id)
            result.append(item)
    return result
