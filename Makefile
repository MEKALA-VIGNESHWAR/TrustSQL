PYTHON ?= python
SPLIT ?= dev
CONFIG ?= F

.PHONY: seed migrate test eval eval-validate eval-gold-check eval-tests eval-fake eval-live eval-ablation eval-calibrate eval-final

seed:
	$(PYTHON) data/demo_shop/seed.py

migrate:
	cd backend && $(PYTHON) -m alembic upgrade head

test:
	cd backend && $(PYTHON) -m ruff check app tests scripts ../eval ../data/demo_shop/seed.py
	cd backend && $(PYTHON) -m pytest -v
	cd frontend && npm run lint && npm test && npm run build

eval-validate:
	$(PYTHON) -m eval.harness --mode validate --dataset demo_shop

eval-gold-check:
	$(PYTHON) eval/build_demo_shop_benchmark.py

eval-tests:
	cd backend && $(PYTHON) -m pytest tests/test_eval_harness.py tests/test_semantic_verifier_benchmark.py tests/test_confidence.py -v

eval-fake:
	$(PYTHON) -m eval.harness --mode fake --dataset demo_shop --split $(SPLIT) --config $(CONFIG) --run-name fake_integration_$(SPLIT)_$(CONFIG)

eval-live:
	$(PYTHON) -m eval.harness --mode live --dataset demo_shop --split $(SPLIT) --config $(CONFIG) --run-name live_$(SPLIT)_$(CONFIG)

eval-ablation:
	$(PYTHON) -m eval.harness --mode ablation --dataset demo_shop --split $(SPLIT) --run-name ablation_$(SPLIT)

eval-calibrate:
	cd backend && $(PYTHON) scripts/train_confidence.py --input ../eval/reports/calibration_records.jsonl

eval-final:
	$(PYTHON) -m eval.harness --mode live --dataset demo_shop --split test --config F --run-name final_heldout_test_F

eval: eval-live
