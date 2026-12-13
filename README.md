# TrustSQL

A reliable natural-language-to-SQL analytics copilot with a semantic layer, safety guardrails, calibrated confidence, and a reproducible evaluation harness.

## Repository Structure

Follows Section 6 of the implementation plan:

- `backend/` — FastAPI application (`app/api/`, `app/core/`, `app/llm/`, `app/db/`, `app/schemas/`), `tests/`, `Dockerfile`, and `requirements.txt`
- `frontend/` — React 18 + Vite + TypeScript + Tailwind CSS + shadcn/ui application, `Dockerfile`, and `nginx.conf`
- `eval/` — Evaluation harness, datasets (`bird_dev/`, `spider_dev/`, `custom/`), and generated reports (`reports/`)
- `data/` — Target `demo_shop` database schema/seed (`demo_shop/`) and semantic layer YAML (`semantic/`)
- `docs/` — Architecture docs, final report, and screenshots

### Approved Additions
- `Makefile` — Convenience targets (`seed`, `migrate`, `test`, `eval`) per Section 13 (not a new top-level code folder)
- `.github/` — GitHub Actions CI workflow (`.github/workflows/ci.yml`) per Section 13

## Setup & Quick Start

1. Copy `.env.example` to `.env` and fill in any required local secrets.
2. Start all services:
   ```bash
   docker compose up --build -d
   ```
3. Create the backend virtualenv and seed `demo_shop` (deterministic ~50,000 orders):
   ```powershell
   python -m venv backend\.venv
   backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
   backend\.venv\Scripts\python.exe data\demo_shop\seed.py
   ```
   (Git Bash: use forward slashes, e.g. `backend/.venv/Scripts/python.exe`.)
4. Open the UI at `http://localhost:3000` and check API health at `http://localhost:8000/api/health`.

## Windows (PowerShell / Git Bash) Equivalents for `Makefile` Targets

On Windows where `make` may not be installed, run these equivalent commands from the repository root:

### `make seed`
- **PowerShell:**
  ```powershell
  backend\.venv\Scripts\python.exe data\demo_shop\seed.py
  ```
- **Git Bash:**
  ```bash
  backend/.venv/Scripts/python.exe data/demo_shop/seed.py
  ```

### `make migrate`
- **PowerShell / Git Bash:**
  ```powershell
  Push-Location backend; .\.venv\Scripts\alembic.exe upgrade head; Pop-Location
  ```

### `make test`
- **PowerShell:**
  ```powershell
  Push-Location backend; .\.venv\Scripts\ruff.exe check app tests ..\data\demo_shop\seed.py; .\.venv\Scripts\pytest.exe -v; Pop-Location; Push-Location frontend; npm run lint; npm test; npm run build; Pop-Location
  ```
- **Git Bash:**
  ```bash
  (cd backend && .venv/Scripts/ruff.exe check app tests ../data/demo_shop/seed.py && .venv/Scripts/pytest.exe -v) && (cd frontend && npm run lint && npm test && npm run build)
  ```

### `make eval`
- Runs the offline evaluation harness (configs A–F) on the demo_shop dataset
  and prints the config-F summary. Note: the offline harness requires explicit
  predictions to score accuracy; without them it reports missing predictions
  rather than synthetic perfect scores.
- **PowerShell / Git Bash:** see the `eval` target in the `Makefile`.
