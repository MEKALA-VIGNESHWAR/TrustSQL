.PHONY: seed migrate test eval

seed:
	backend/.venv/Scripts/python.exe data/demo_shop/seed.py

migrate:
	cd backend && .venv/Scripts/alembic.exe upgrade head

test:
	cd backend && .venv/Scripts/ruff.exe check app tests ../data/demo_shop/seed.py
	cd backend && .venv/Scripts/pytest.exe -v
	cd frontend && npm run lint && npm test && npm run build

eval:
	cd backend && .venv/Scripts/python.exe -c "import sys; sys.path.insert(0, '..'); from pathlib import Path; from eval.harness import load_demo_shop_dataset, run_configs_a_to_f; items = load_demo_shop_dataset(Path('../eval/datasets/custom/demo_shop_eval.json')); print(run_configs_a_to_f(items)['F'])"
