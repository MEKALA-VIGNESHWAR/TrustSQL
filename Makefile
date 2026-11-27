.PHONY: seed migrate test eval

seed:
	backend/.venv/Scripts/python.exe data/demo_shop/seed.py

migrate:
	@echo "Alembic migrations are deferred until app tables are added in a later phase."

test:
	cd backend && .venv/Scripts/ruff.exe check app tests ../data/demo_shop/seed.py
	cd backend && .venv/Scripts/pytest.exe -v
	cd frontend && npm run lint && npm test && npm run build

eval:
	@echo "Evaluation harness will be implemented in Phase 1."
