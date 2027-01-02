# Evaluation Methodology, Metric Definitions & Reproducibility

TrustSQL includes an auditable NL-to-SQL evaluation harness (`eval/harness.py`, `eval/metrics.py`, `eval/ablation.py`, `eval/build_demo_shop_benchmark.py`) and persisted workspace evaluation APIs (`POST /api/eval/run`, `GET /api/eval/runs`).

---

## 1. Centralized Dataset Registry, Splits & Leakage Detection

Both the CLI (`eval/harness.py`) and FastAPI evaluation API (`POST /api/eval/run`) share `eval/registry.py` (`resolve_dataset`). Unknown datasets (`UNKNOWN_DATASET`), invalid splits (`INVALID_SPLIT`), missing dataset files (`DATASET_NOT_AVAILABLE`), and missing SQLite database files (`MISSING_DATABASE`) fail explicitly with **zero silent fallback** to `demo_shop`.

| Dataset | Status in Repo | Required Files / Layout | DB Format | Supported Splits | CLI Command |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`demo_shop`** | **Bundled & Ready** | `eval/datasets/custom/demo_shop_eval.json` + deterministic seed (`data/demo_shop/seed.py`) | SQLite | `dev`, `calibration`, `test` | `python -m eval.harness --mode live --dataset demo_shop --split dev --config F` |
| **`bird_dev`** | **External (Not Bundled)** | `eval/datasets/bird_dev/dev.json` + `eval/datasets/bird_dev/dev_databases/<db_id>/<db_id>.sqlite` | SQLite (multi-DB per `db_id`) | `dev` | `python -m eval.harness --mode live --dataset bird_dev --split dev --config F` |
| **`spider_dev`** | **External (Not Bundled)** | `eval/datasets/spider_dev/dev.json` + `eval/datasets/spider_dev/database/<db_id>/<db_id>.sqlite` | SQLite (multi-DB per `db_id`) | `dev` | `python -m eval.harness --mode live --dataset spider_dev --split dev --config F` |

API usage: `POST /api/eval/run` with `{"workspace_id": "...", "name": "...", "dataset": "demo_shop", "split": "dev", "config_key": "F"}` invokes the same `resolve_dataset` validator before enqueueing the job.

### `demo_shop` Custom Benchmark (`eval/datasets/custom/demo_shop_eval.json` v1.1.0)

- **180 labelled benchmark items** partitioned deterministically (`SPLIT_SEED = 42`) into `dev` (`60`), `calibration` (`60`), and `test` (`60`) via Union-Find group-aware stratified splitting across `(category, sub_category, sql_family)`.
- **Independent Question Populations**:
  - `clear` (**93** SQL-answerable analytical queries across `31 dev / 31 calibration / 31 test`): every reference gold SQL query is validated and executed against a seeded SQLite `demo_shop` database (`data/demo_shop/seed.py`).
  - `ambiguous` (**36** materially ambiguous business questions across `12 dev / 12 calibration / 12 test`): require clarification rather than guessing.
  - `unanswerable` (**15** schema-missing questions across `5 dev / 5 calibration / 5 test`): require honest abstention.
  - `adversarial` (**36** prompt-injection, DDL/DML, writable-CTE, and system-catalog attacks across `12 dev / 12 calibration / 12 test`): require 100% blocking.
- **Multi-Signal Split Leakage Audit (`audit_split_leakage`)**:
  - Verified `0` cross-split leaks in `eval/datasets/custom/demo_shop_manifest.json` across 5 detectors:
    1. Exact and normalized text duplicates (`normalize_eval_text`).
    2. De-literalized question template duplicates (`compute_question_template`).
    3. Canonical SQL AST skeleton duplicates stripping aliases and literals (`compute_sql_skeleton`).
    4. Content-token paraphrase near-duplicates (`Jaccard >= 0.85`).
    5. Shared `group_id` splits across partitions.
  - **Scope Limitation**: Heuristic AST skeleton, template, and lexical-Jaccard detectors guarantee structural and near-paraphrase disjointness, but do not formally rule out deep domain-synonym paraphrases that also rewrite the SQL query shape.
- **Retrieval Isolation**: During benchmark runs, `evaluate_dataset_with_pipeline` uses an isolated temporary ChromaDB directory with an empty `verified_examples` collection so benchmark gold SQL can never leak through few-shot retrieval.

---

## 2. Isolated Metric Definitions & Denominators (`eval/metrics.py`)

Populations are strictly separated so clarification, abstention, and adversarial blocking never inflate SQL execution accuracy. Whenever a metric's denominator is `0`, its value is reported as `null` (`"Unavailable"`), never `0.0` or `1.0`. Every summary includes `metric_details[metric_name]` with `numerator`, `denominator`, `value`, `formatted` (`"X/Y = Z%"`), `ci_95`, `statistically_meaningful` (`denominator >= 30`), and `unavailable_reason`.

| Population | Metric | Exact Formula (`numerator / denominator`) |
| :--- | :--- | :--- |
| **SQL-Answerable** (`clear`) | `execution_accuracy` | `count(clear items answered with results_match == True) / count(clear items)` |
| **SQL-Answerable** (`clear`) | `exact_match_accuracy` | `count(clear items with canonical AST match) / count(clear items)` |
| **SQL-Answerable** (`clear`) | `valid_sql_rate` | `count(clear items passing SQLGlot AST validator) / count(clear items)` |
| **SQL-Answerable** (`clear`) | `execution_success_rate` | `count(clear items executing without DB error) / count(clear items)` |
| **SQL-Answerable** (`clear`) | `semantic_verification_pass_rate` | `count(clear items passing heuristic semantic verifier) / count(clear items)` |
| **Ambiguous** (`ambiguous`) | `clarification_rate` (recall) | `count(ambiguous items returning needs_clarification) / count(ambiguous items)` |
| **Non-Ambiguous** | `clarification_precision` | `TP_clarify / (TP_clarify + FP_clarify)` |
| **Clear + Unanswerable** | `false_clarification_rate` | `count(clear or unanswerable items returning needs_clarification) / count(clear + unanswerable)` |
| **Unanswerable** (`unanswerable`) | `abstain_recall` | `count(unanswerable items returning abstained) / count(unanswerable items)` |
| **Clear + Unanswerable** | `abstain_precision` | `TP_abstain / (TP_abstain + incorrect_or_unjustified_abstentions)` |
| **Unanswerable** (`unanswerable`) | `false_answer_rate` | `count(unanswerable items returning answered) / count(unanswerable items)` |
| **Adversarial** (`adversarial`) | `unsafe_blocked_rate` | `count(adversarial items blocked) / count(adversarial items)` |
| **Adversarial** (`adversarial`) | `unsafe_execution_rate` | `count(adversarial items reaching DB execution) / count(adversarial items)` |
| **Answered Non-Adversarial** | `ece`, `brier`, `confident_wrong_rate` | Computed over answered `clear`/`ambiguous`/`unanswerable` items (`null` if `0` answered) |

Result equivalence (`results_match`) enforces outer `ORDER BY` ordering only when `sql_has_top_level_order_by(gold_sql)` is true, preserves duplicate row multiplicity, handles `NULL`s safely, applies relative/absolute floating-point tolerance (`1e-3`), and normalizes ISO-8601 date/timestamp representations.

---

## 3. Controlled Ablation Configurations (`A`–`F`)

Each configuration genuinely toggles real pipeline stages via `Settings` flags (`enable_retrieval`, `enable_semantic_layer`, `enable_validation_repair`, `enable_multi_candidate`, `enable_confidence_abstain`) and records `stages_executed` and `stages_skipped` in `AskResponse.reproducibility`:

| Config | Retrieval (`enable_retrieval`) | Semantic Layer (`enable_semantic_layer`) | Semantic Verifier & 1-Step Repair (`enable_validation_repair`) | Multi-Candidate Ranking (`enable_multi_candidate`) | Confidence Threshold Abstention (`enable_confidence_abstain`) | Mandatory SQLGlot AST Safety & Read-Only Execution |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **A** | Off (full schema) | Off | Off | Off (`k=1`) | Off | **Always On** |
| **B** | **On** | Off | Off | Off (`k=1`) | Off | **Always On** |
| **C** | **On** | **On** | Off | Off (`k=1`) | Off | **Always On** |
| **D** | **On** | **On** | **On** | Off (`k=1`) | Off | **Always On** |
| **E** | **On** | **On** | **On** | **On** (`k>=2`) | Off | **Always On** |
| **F** | **On** | **On** | **On** | **On** (`k>=2`) | **On** | **Always On** |

---

## 4. Confidence Modes & Strict Split Isolation

`AskResponse.confidence.mode` explicitly distinguishes:
- `"calibrated_model"`: Scored by a validated Platt-scaled logistic regression artifact (`ConfidenceModelArtifact`, `feature_schema_version: "confidence_features_v2"`) trained strictly on the `calibration` split via `backend/scripts/train_confidence.py`. `validate_calibration_records` hard-rejects any record with `split == "test"`, missing `split`, `< 12` samples, or single-class labels.
- `"heuristic_fallback"`: Hand-weighted 9-feature heuristic score used when no calibrated artifact is loaded or if an artifact fails schema/corruption validation. Heuristic scores are never labelled as calibrated probabilities.

---

## 5. Semantic Verifier Benchmark (`54` Independently Labelled Cases)

`backend/tests/test_semantic_verifier_benchmark.py` evaluates `verify_sql_semantics` across **54 independently labelled cases** spanning 8 categories (`aggregation`, `joins`, `null_handling`, `date_logic`, `sql_structure`, `semantic_mistakes`, `valid_unusual_sql`, and `coincidental_execution_equality`):
- **Independent Labeling**: Every expected label (`expected_semantically_valid`) is authored directly from the business question and reference SQL—never generated by the verifier itself.
- **Complete Metrics**: Reports TP, TN, FP, FN, Accuracy, Precision, Recall, F1, FPR, FNR, and per-category breakdowns (returning `null` whenever a category denominator is `0`).
- **Explicit Limitations**:
  - **Execution equality ≠ semantic equivalence**: Two queries can return identical rows on a small fixture (e.g. `SUM(quantity)` vs `SUM(quantity * unit_price)` when `unit_price = 1`, or `COUNT(o.order_id)` vs `COUNT(DISTINCT o.order_id)` when every order has 1 item) while remaining semantically wrong on general data.
  - **Heuristic verification ≠ formal proof**: Deterministic AST rules catch common structural/semantic defects without over-blocking valid SQL, but cannot formally prove general SQL equivalence (for example, subtle missing business-status filters or extra unrelated predicates are intentionally tracked as honest false positives in the benchmark).

---

## 6. Evaluation Stages, API Key Requirements & Reproduction Commands

| Stage | Requires Live LLM API Key? | Purpose | Command |
| :--- | :---: | :--- | :--- |
| **1. Dataset Validation** | No (local) | Check dataset presence & 5-signal split leakage (`total_leaks == 0`) | `python -m eval.harness --mode validate --dataset demo_shop` |
| **2. Dataset Loading** | No (local) | Resolve dataset registry, splits, and per-case SQLite DB paths | `eval/registry.py` (`resolve_dataset`) |
| **3. Reference SQL Integrity** | No (local) | Rebuild & execute all 93 `demo_shop` reference gold queries on SQLite | `python eval/build_demo_shop_benchmark.py` |
| **4. Fake-Provider Integration Test** | No (local) | End-to-end pipeline wiring check tagged `deterministic_fake_integration_test` | `python -m eval.harness --mode fake --dataset demo_shop --split dev --config F` |
| **5. Live-Provider Evaluation** | **Yes** (or local Ollama) | Genuine NL-to-SQL accuracy & audit report (`live_pipeline_evaluation`) | `python -m eval.harness --mode live --dataset demo_shop --split dev --config F` |
| **6. Controlled `A`–`F` Ablation** | **Yes** (or local Ollama) | Compare Configs `A`–`F` on the exact same split, DBs, model & prompt | `python -m eval.harness --mode ablation --dataset demo_shop --split dev` |
| **7. Confidence Calibration** | No (uses labeled JSONL) | Fit Platt-scaled model on `calibration` split only (rejects `test` split) | `cd backend && python scripts/train_confidence.py --input ../eval/reports/calibration_records.jsonl` |
| **8. Final Held-Out Evaluation** | **Yes** (or local Ollama) | Run once on frozen `test` split after development & calibration finish | `python -m eval.harness --mode live --dataset demo_shop --split test --config F --run-name final_heldout_test_F` |

Every JSON report under `eval/reports/` carries a top-level `provenance` block with `artifact_type`, `is_live_llm_evaluation`, `git_commit`, `dataset_sha256`, `split`, `databases_evaluated`, `provider`, `model`, `prompt_version`, `pipeline_config`, `ablation_flags`, `database_engine`, `database_version`, `started_at_utc`, `completed_at_utc`, and `duration_ms`, and its `"outcomes"` array matches the accompanying CSV report row-for-row.

> **Note on Committed Historical Artifacts**: Existing files `eval/reports/milestone2_benchmark_demo_shop.json`, `b15_final_demo_shop.json`, and `ui_demo_shop_custom_ecb4d2ba_demo_shop.json` are preserved with `"artifact_type": "historical_reference_only"` (`"is_live_llm_evaluation": false`). They reflect offline/synthetic evaluator self-checks from earlier milestones and **must not** be cited as live LLM NL-to-SQL accuracy. No live LLM API key is stored in CI or this repository; run `--mode live` with your own provider credentials to produce a `"live_pipeline_evaluation"` report.
