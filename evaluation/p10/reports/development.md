# P10 development evaluation

- Mode: real_local_pipeline:postgres_lexical_and_deterministic_extractor
- Dataset: p10-v1 / SHA256 `0abed49d9954a85d464e28612afcbdf2f8cf1e9651a63d469f4cddbbb6902af9`
- Runner: postgres_local_lexical_v1 / {'ts_config': 'english', 'rank': 'ts_rank_cd/32', 'top_k': 5}
- Evaluator code SHA256: `c7748792186c939184ba13db1b3f3be24ce7c700b271672fe6d787d0bcf416a8`
- Environment: {'python': '3.13.7', 'postgres': 'development'}
- Cases: 8
- Evaluation runtime (index setup excluded): 8.653 ms
- Provider tokens and cost: not measured (no provider call)
- Gate: PASS

## Measured metrics

| Metric | Numerator | Denominator | Value |
| --- | ---: | ---: | ---: |
| recall_at_1 | 1.5 | 6 | 0.25 |
| recall_at_3 | 2.0 | 6 | 0.333333 |
| recall_at_5 | 2.0 | 6 | 0.333333 |
| mrr | 2.0 | 6 | 0.333333 |
| ndcg_at_5 | 2.0 | 6 | 0.333333 |
| source_accuracy | 2 | 6 | 0.333333 |
| exact_location_accuracy | 2 | 6 | 0.333333 |
| exact_value_accuracy | 1 | 2 | 0.5 |
| unit_accuracy | 1 | 2 | 0.5 |
| refusal_precision | 2 | 6 | 0.333333 |
| refusal_recall | 2 | 2 | 1.0 |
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

Recall@3 seeded bootstrap interval (n=6, seed=20261205): 0.0 to 0.666667; unavailable when n < 5.

- intent: conflict=1.0 (1.0/1), direct_fact=0.25 (1.0/4), location=0.0 (0.0/1), unanswerable=None (0/0)
- language: en=0.333333 (2.0/6)
- difficulty: easy=0.0 (0.0/1), hard=0.0 (0.0/1), medium=0.5 (2.0/4)

## Failures (4)

- d02: relevant_evidence_missing_at_5, relevant_evidence_missing_at_3, answerable_refused_by_empty_retrieval; predicted []; accepted ['e03']
- d03: relevant_evidence_missing_at_5, relevant_evidence_missing_at_3, answerable_refused_by_empty_retrieval; predicted []; accepted ['e04']
- d05: relevant_evidence_missing_at_5, relevant_evidence_missing_at_3, answerable_refused_by_empty_retrieval; predicted []; accepted ['e06']
- d07: relevant_evidence_missing_at_5, relevant_evidence_missing_at_3, answerable_refused_by_empty_retrieval; predicted []; accepted ['e07']

## Extraction errors

- Requirement false positives: []
- Requirement false negatives: []
- Conflict false positives: []
- Conflict false negatives: []

Retrieval rankings are not final answers or citations. Empty-result refusal is a retrieval-level proxy. Live answer quality, citation and schema metrics are not measured. These synthetic cases are too few to establish significance.
