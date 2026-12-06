# Frozen P10 retrieval comparison for the local release

The 2026-12-06 run used the unchanged `p10-v1` dataset, SHA-256 `0abed49d9954a85d464e28612afcbdf2f8cf1e9651a63d469f4cddbbb6902af9`. The runner received each query and authorized project, never the accepted evidence IDs. It uploaded the 12 clean-room passages as separate DOCX documents into two isolated local projects, waited for the real ingestion and indexing workers, checked that the first identity could not see the second project, then queried the authenticated API. All three configurations used the same indexed corpus, 8 development cases, 8 held-out cases, and top five hits. No paid provider was called. Run:

```powershell
docker compose up --build --detach --wait
python scripts/tasks.py migrate
python scripts/p14_endpoint_evaluate.py --base-url http://127.0.0.1:8000 --output evaluation/p15/reports
```

| Configuration | Development Recall@3 | Held-out Recall@3 | Held-out MRR | Empty-retrieval refusal, held-out | Tenant hits |
| --- | ---: | ---: | ---: | ---: | ---: |
| Lexical | 2/6 | **0/7** | 0 | 1/1 | 0 |
| Dense, the answer API default | 6/6 | 6.5/7 | 0.928571 | 0/1 | 0 |
| Explicit fused + reranked | 6/6 | 7/7 | 0.928571 | 0/1 | 0 |

The 6.5 numerator is a mean of per-case fractional recall across seven answerable cases; it is not a count of six and a half documents. The held-out hybrid result is a small synthetic retrieval result, not an accuracy estimate for new documents. Dense and fused-reranked returned evidence for the unanswerable held-out case, so their **empty-retrieval refusal failed**. The grounded answer pipeline has a separate sufficiency gate, but this evaluation did not measure final refusals, citations, schema validity, answer quality, or model cost. All provider/answer metrics in the reports remain unmeasured. The reported requirement and conflict metrics come from P10's deterministic corpus extractor, not the endpoint extraction workflow.

These endpoint reports are comparable **to each other** because the data, case order, API, and index were the same. They are not directly identical to the original P10 temporary-table lexical experiment: the endpoint run converts PDF and DOCX source snippets to separate DOCX documents, so page and revision provenance differ. The original [P10 lexical report](../evaluation/p10/reports/held_out.md) remains visible at 0/7, and the new endpoint lexical result independently remains 0/7. No held-out labels were used to change model weights, prompts, fusion parameters, or the regression threshold. The development gate remains 0.30; the held-out set has no quality threshold. Detailed rankings and failure IDs are in [the six local reports](../evaluation/p15/reports/).

The code default for P08 answers is `dense` (`QuestionSubmission.retrieval_configuration`), and the general P07 search route requires an explicit configuration. Thus the fused-reranked path is an available hybrid mode, **not** the production default. The production adapter for answer generation was not exercised because it needs an approved paid-provider credential.

## Specific failures and next experiments

Lexical retrieval returned no evidence for every answerable held-out case (`h01`–`h06`, `h08`), so its correct empty result on the unanswerable `h07` is not useful alone. A next experiment would inspect tokenization and query normalization on the **development** split, then freeze the change before reevaluating held-out cases. No such tuning was performed for this release. Dense and fused-reranked returned unrelated passages on `h07`; fused ranked the hostile-note passage `e06` first. That is an empty-retrieval refusal failure and a concrete reason to test a relevance/sufficiency threshold and hostile-content handling separately. The answer pipeline's own refusal gate may still reject it, but no answer-level claim follows from these retrieval reports. A larger, independently sourced evaluation is needed before any general quality claim.
