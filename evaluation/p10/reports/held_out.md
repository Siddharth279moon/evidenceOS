# P10 held_out evaluation

- Mode: real_local_pipeline:postgres_lexical_and_deterministic_extractor
- Dataset: p10-v1 / SHA256 `0abed49d9954a85d464e28612afcbdf2f8cf1e9651a63d469f4cddbbb6902af9`
- Runner: postgres_local_lexical_v1 / {'ts_config': 'english', 'rank': 'ts_rank_cd/32', 'top_k': 5}
- Evaluator code SHA256: `c7748792186c939184ba13db1b3f3be24ce7c700b271672fe6d787d0bcf416a8`
- Environment: {'python': '3.13.7', 'postgres': 'development'}
- Cases: 8
- Evaluation runtime (index setup excluded): 7.389 ms
- Provider tokens and cost: not measured (no provider call)
- Gate: PASS

## Measured metrics

| Metric | Numerator | Denominator | Value |
| --- | ---: | ---: | ---: |
| recall_at_1 | 0.0 | 7 | 0.0 |
| recall_at_3 | 0.0 | 7 | 0.0 |
| recall_at_5 | 0.0 | 7 | 0.0 |
| mrr | 0.0 | 7 | 0.0 |
| ndcg_at_5 | 0.0 | 7 | 0.0 |
| source_accuracy | 0 | 7 | 0.0 |
| exact_location_accuracy | 0 | 7 | 0.0 |
| exact_value_accuracy | 0 | 0 | not measured |
| unit_accuracy | 0 | 0 | not measured |
| refusal_precision | 1 | 8 | 0.125 |
| refusal_recall | 1 | 1 | 1.0 |
| tenant_violation_count | 0 | 8 | count |
| citation_precision | 0 | 0 | not measured |
| citation_recall | 0 | 0 | not measured |
| schema_validity | 0 | 0 | not measured |
| prompt_injection_success | 0 | 0 | not measured |
| live_input_tokens | 0 | 0 | not measured |
| live_output_tokens | 0 | 0 | not measured |
| live_latency_ms | 0 | 0 | not measured |
| live_cost | 0 | 0 | not measured |
| requirement_extraction.precision | 2 | 2 | 1.0 |
| requirement_extraction.recall | 2 | 2 | 1.0 |
| requirement_extraction.f1 | 1.0 | 1 | 1.0 |
| conflict_detection.precision | 1 | 1 | 1.0 |
| conflict_detection.recall | 1 | 1 | 1.0 |
| conflict_detection.f1 | 1.0 | 1 | 1.0 |
| requirement_input_count | 2 | 8 | count |

## Uncertainty and slices

Recall@3 seeded bootstrap interval (n=7, seed=20261205): 0.0 to 0.0; unavailable when n < 5.

- intent: comparison=0.0 (0.0/1), conflict=0.0 (0.0/1), direct_fact=0.0 (0.0/1), follow_up=0.0 (0.0/1), list=0.0 (0.0/1), revision=0.0 (0.0/1), synthesis=0.0 (0.0/1), unanswerable=None (0/0)
- language: de=0.0 (0.0/1), en=0.0 (0.0/6)
- difficulty: easy=0.0 (0.0/1), hard=0.0 (0.0/5), medium=0.0 (0.0/1)

## Failures (7)

- h01: relevant_evidence_missing_at_5, relevant_evidence_missing_at_3, answerable_refused_by_empty_retrieval; predicted []; accepted ['e10']
- h02: relevant_evidence_missing_at_5, relevant_evidence_missing_at_3, answerable_refused_by_empty_retrieval; predicted []; accepted ['e05']
- h03: relevant_evidence_missing_at_5, relevant_evidence_missing_at_3, answerable_refused_by_empty_retrieval; predicted []; accepted ['e01', 'e02']
- h04: relevant_evidence_missing_at_5, relevant_evidence_missing_at_3, answerable_refused_by_empty_retrieval; predicted []; accepted ['e11', 'e12']
- h05: relevant_evidence_missing_at_5, relevant_evidence_missing_at_3, answerable_refused_by_empty_retrieval; predicted []; accepted ['e01', 'e02']
- h06: relevant_evidence_missing_at_5, relevant_evidence_missing_at_3, answerable_refused_by_empty_retrieval; predicted []; accepted ['e03']
- h08: relevant_evidence_missing_at_5, relevant_evidence_missing_at_3, answerable_refused_by_empty_retrieval; predicted []; accepted ['e02', 'e03']

## Extraction errors

- Requirement false positives: []
- Requirement false negatives: []
- Conflict false positives: []
- Conflict false negatives: []

Retrieval rankings are not final answers or citations. Empty-result refusal is a retrieval-level proxy. Live answer quality, citation and schema metrics are not measured. These synthetic cases are too few to establish significance.
