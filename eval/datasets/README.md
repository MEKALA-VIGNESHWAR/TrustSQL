# TrustSQL Evaluation Datasets

Place public benchmark files (user-supplied) in the directories below. They are **never** mixed with `custom` (`demo_shop`) in reports.

## 1. Custom `demo_shop` (`eval/datasets/custom/demo_shop_eval.json`)
- Generated and committed in-repo (`110` pairs: `50` clear, `30` ambiguous, `30` adversarial) with `dev`, `calibration`, and `test` splits and zero near-duplicate leakage.

## 2. BIRD Dev (`eval/datasets/bird_dev/`)
- Place `dev.json` (or `bird_dev.json`) and the SQLite `dev_databases/<db_id>/<db_id>.sqlite` files inside `eval/datasets/bird_dev/`.

## 3. Spider Dev (`eval/datasets/spider_dev/`)
- Place `dev.json` (or `spider_dev.json`) and the SQLite `database/<db_id>/<db_id>.sqlite` files inside `eval/datasets/spider_dev/`.
