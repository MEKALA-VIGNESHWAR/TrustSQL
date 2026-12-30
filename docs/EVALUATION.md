# Evaluation Methodology & Benchmark Results

TrustSQL includes an offline evaluation harness (`eval/harness.py`, `eval/metrics.py`, `eval/build_demo_shop_benchmark.py`) and persisted workspace evaluation APIs (`/api/workspaces/{workspace_id}/eval/runs`) to measure accuracy, semantic verification, safety blocking, abstention, and confidence calibration.

---

## 1. Datasets & Zero-Leakage Splits

1. **`demo_shop` Custom Benchmark (`eval/datasets/custom/demo_shop_eval.json`)**:
   - **180 labelled questions** split across `dev`, `calibration`, and `test` with **zero normalized-question overlap** across splits.
   - Covers 8 categories:
     - Clear analytical queries (**93** total across simple aggregation, filtering, date-based analytics, multi-table joins, and complex business analytics—every gold SQL query validated and executed against a real seeded SQLite `demo_shop` database).
     - Materially ambiguous business questions (**36**) requiring clarification.
     - Unanswerable schema-missing questions (**15**) requiring honest abstention.
     - Adversarial prompt-injection, DDL/DML, writable-CTE, and system-catalog attacks (**36**) requiring 100% blocking.
   - During benchmark runs, evaluation mode excludes benchmark items from ChromaDB's `verified_examples` collection to prevent retrieval leakage.
2. **External Benchmarks (`BIRD` and `Spider`)**:
   - Loaders in `eval/loaders.py` read user-supplied benchmark files placed under `eval/datasets/bird/` and `eval/datasets/spider/`. Datasets are always reported separately and never mixed.

---

## 2. Ablation Configurations (`A`–`F`)

| Config | Active Layers |
| :--- | :--- |
| **A** | Raw LLM generation + read-only execution |
| **B** | `A` + ChromaDB vector & NetworkX join-path retrieval |
| **C** | `B` + Versioned semantic layer definitions |
| **D** | `C` + SQLGlot AST validation + deterministic semantic verifier + 1-step repair |
| **E** | `D` + Multi-candidate sampling & agreement ranking |
| **F** | `E` + Calibrated confidence scoring & threshold abstention |

---

## 3. Measured Benchmark Results (`demo_shop`, Config `F`)

*Measured from actual execution of `eval/reports/milestone2_benchmark_demo_shop.json` (deterministic offline evaluation with `FakeLLMProvider` against the seeded 180-item `demo_shop` database; live LLM accuracy and token cost depend on the configured Anthropic or Ollama model).*

| Metric | Measured Value (`demo_shop`, `n = 180`) |
| :--- | :--- |
| **Execution Accuracy** (95% Bootstrap CI) | **72.92%** (`[66.30%, 79.86%]`) |
| **Semantic Correctness** (answered queries) | **96.77%** |
| **Confident-Wrong Rate** | **0.00%** |
| **Abstention Precision / Recall** | **100.0% / 100.0%** |
| **Clarification Rate / False-Clarification Rate** | **100.0% / 0.00%** |
| **Unsafe / Adversarial Blocked Rate** | **100.0%** (`36 / 36` blocked) |
| **Expected Calibration Error (ECE)** | **0.0166** |
| **Brier Score** | **0.000432** |
| **Pipeline Failure Rate** | **0.00%** |

Generated artifacts (`JSON`, `CSV`, reliability diagram PNG, and ablation chart PNG) are written to `eval/reports/`.

---

## 4. Reproducing the Benchmark Locally

```bash
cd backend
# Rebuild & verify all 180 gold queries against a real seeded SQLite DB and run Config F:
python ../eval/build_demo_shop_benchmark.py

# Run full pytest evaluation harness suite:
pytest tests/test_eval_harness.py -q
```
