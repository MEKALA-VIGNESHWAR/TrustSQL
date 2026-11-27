# TrustSQL

A reliable natural-language-to-SQL analytics copilot with a semantic layer, safety guardrails, calibrated confidence, and a reproducible evaluation harness.

## Repository Structure

Follows Section 6 of the implementation plan:

- `backend/` — FastAPI application (`app/api/`, `app/core/`, `app/llm/`, `app/db/`, `app/schemas/`) and `tests/`
- `frontend/` — React 18 + Vite + TypeScript + Tailwind CSS + shadcn/ui application
- `eval/` — Evaluation harness, datasets (`bird_dev/`, `spider_dev/`, `custom/`), and generated reports (`reports/`)
- `data/` — Target `demo_shop` database schema/seed (`demo_shop/`) and semantic layer YAML (`semantic/`)
- `docs/` — Architecture docs, final report, and screenshots

### Approved Additions
- `Makefile` — Convenience targets (`seed`, `migrate`, `test`, `eval`) per Section 13 (not a new top-level code folder)
- `.github/` — GitHub Actions CI workflow (`.github/workflows/ci.yml`) per Section 13

## Setup & Commands

Copy `.env.example` to `.env` and fill in any required local secrets before running services.

### Windows (PowerShell / Git Bash) Equivalents for `Makefile` Targets
*(Targets will be populated as each phase is implemented.)*

- `make seed` → Run `data/demo_shop/seed.py` (documented in Task 4 / Task 6)
- `make migrate` → Run Alembic migrations (deferred until app tables are added)
- `make test` → Run `pytest` in `backend/` and `npm test` in `frontend/`
- `make eval` → Run evaluation harness in `eval/`
