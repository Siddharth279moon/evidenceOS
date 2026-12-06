# P10 offline evaluation

## Run

Start the existing local PostgreSQL service, then run:

```powershell
uv run python scripts/p10_evaluate.py --split ci --gate
uv run python scripts/p10_evaluate.py --split full
```

The first command writes `evaluation/p10/reports/ci.json` and `.md` and exits nonzero on a regression. The second writes separate development and held-out JSON and Markdown reports. Neither command needs an OpenAI credential. The full run does not apply a quality gate. The dataset checksum in `evaluation/p10/manifest-v1.json` is checked before predictions; the held-out labels are frozen. Reports contain a measured evaluation runtime, which varies by machine. Remove `runtime_ms` and `environment` when comparing deterministic outputs byte for byte. The pure `evaluate` output, including the seeded bootstrap interval, is deterministic for a fixed runner and dataset.

## What is measured

The runner receives only the query text and authorized project. It loads synthetic passages into a temporary PostgreSQL table, applies the same English text search configuration and `ts_rank_cd(...,32)` lexical primitive as P07, and returns the top five hits. It does not receive a gold intent, answer, evidence ID, or citation. This is a measured lexical retrieval component, **not** the full authenticated P07 service, hybrid search, P08 answer service, or an end-to-end answer. The deterministic P09 candidate extractor receives explicitly assigned `requirement_inputs`; labels remain scorer-only. Its conflict comparison uses normalized quantities. No provider calls occur.

Retrieval Recall@k is the mean fraction of each answerable case's accepted evidence appearing in the first k hits. MRR uses the first accepted hit. nDCG@5 uses binary relevance and logarithmic rank discount. Source accuracy means the top hit belongs to an accepted document; exact location requires the accepted passage ID, which includes document version and PDF page or DOCX structure. Value accuracy requires exactly one extracted numeric quantity in a top accepted hit and an exact raw numeric match. Unit accuracy compares P09 canonical units in that quantity. Requirement and conflict precision/recall/F1 compare predicted source IDs and unordered source pairs to independent labels; an empty denominator is null. Refusal precision/recall here describe **empty retrieval**, not a supported final answer. The report retains hit rankings and source locations plus false positives and false negatives.

Citation precision/recall, final answer schema validity, prompt-injection success, final refusal, answer quality, provider token use, provider latency and cost are `null` with denominator zero: no answer proposal or provider result exists in this run. P08's historical expected-answer fixture reports, including constant perfect metrics, are **contract tests**, not measured end-to-end answer quality. They have not been removed. Existing P08 validator and authorization tests continue to exercise their contracts. Live P08 provider validation remains deferred to P14.

## Dataset and result

Version `p10-v1` contains 12 clean-room synthetic passages and 16 cases: 8 development and 8 held-out. The CI subset is all eight development cases, covering answerable and missing evidence, a hostile passage, a cross-project probe, requirement extraction, and conflict detection. The held-out set includes German, lists, comparison, synthesis, revisions, follow-ups, missing evidence, and a distinct conflict pair. Every accepted evidence ID resolves to an allowed synthetic source and exact page or structural path. There are no real customer documents.

On the local baseline recorded with this phase, development Recall@3 is **2/6 (0.333333)** and held-out Recall@3 is **0/7**. The held-out German slice is **0/1**. Development empty-result refusal precision is **2/6** and recall **2/2**. The requirement extractor finds **2/2** labelled source statements and the conflict comparator finds **1/1** labelled pair in each split; these are tiny, separate source examples and do not establish general performance. Development's seeded bootstrap Recall@3 interval is reported in the generated report; it is descriptive, not evidence of a significant difference. The worst failures are listed by ID in the reports. English lexical AND-style matching fails on paraphrased queries, and this runner has no German retrieval configuration. We did not change retrieval behavior using held-out answers.

## Regression policy

The CI minimum Recall@3 is **0.30**, set from the measured development baseline of 0.333333. This small allowance covers rounding; losing one of six answerable cases drops to at most 0.166667 and blocks CI. It is a deterministic regression check, not a statistical quality guarantee. A cross-project hit blocks immediately. If an evaluation mode produces an instruction-injection success, fabricated location, or uncited factual claim, the gate blocks immediately. Unknown source IDs and duplicate hits are rejected before scoring. The current retrieval-only mode cannot measure whether an instruction injection succeeded in generation or whether a factual answer was cited; those critical outcomes remain unmeasured and cannot be inferred from the passing gate. A deliberately corrupted report with all four critical/quality violations is covered by unit tests.

The fixed development subset is suitable for fast CI. Keep the held-out labels frozen and do not tune the runner, threshold, or query rewriting against held-out failures. Expand evaluation with the full authenticated retrieval and live answer path in a later phase before making answer-quality claims.
