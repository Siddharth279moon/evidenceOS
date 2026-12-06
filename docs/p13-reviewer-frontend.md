# P13 reviewer frontend

## Start locally

The reviewer UI is a small React/TypeScript app in `frontend/`. It uses the existing FastAPI service through a same-origin Vite development proxy. The normal API remains authoritative for every project, document, citation, and review operation.

From the repository root in PowerShell:

```powershell
docker compose up -d
cd frontend
npm.cmd ci
npm.cmd run dev
```

Open `http://127.0.0.1:5173`. Register test users through the existing API before signing in. The UI uses `/auth/token` and `/auth/me`; access tokens exist only in JavaScript memory. A reload signs the user out. The token is cleared on logout, server `401`, or local expiry. PDF originals are fetched only after an authorized citation context request and displayed as short-lived blob URLs; the UI revokes those URLs when evidence changes or the view closes.

The project owner can create projects within an organization where their membership grants that permission. Project editors can upload, retry failed ingestion, and request indexing. Reviewers can approve, edit, and reject requirements. Viewers can inspect but cannot mutate. The UI hides unavailable controls, and the API checks every operation again. Reviews submit `expected_previous_event_id`; a `409` reloads the current requirement and history before another attempt.

The query screen submits real conversations with lexical retrieval. It labels success, refusal, clarification, failure, and provider failure according to the API response. A missing live provider remains visible as a failure. Citations load the authorized context, the exact parsed page or structural block, and the original PDF page when available. Missing or deleted sources show a safe error. Upload and ingestion errors are visible, with polling capped at 30 checks per job and stopped when the document view closes.

The evaluation screen bundles the generated P10 held-out report from `evaluation/p10/reports/held_out.json` and its Markdown counterpart. These are offline synthetic lexical component results, not project-specific or live answer results. Recall@3 is 0/7. Provider and answer measurements absent from the report are labelled “Not measured.”

## Verify

The browser test requires the local Compose stack and installed Chrome. It starts a second local API on port 8001 with a deterministic provider **only for automated testing**, plus Vite on ports 5173 and 5174. Port 5174 targets the normal API to check the unavailable-provider state. The test creates synthetic users and a project, uploads synthetic PDFs, exercises reviewer and viewer permissions, and verifies authorized project deletion in cleanup. The Node test runner stops its local servers on exit.

```powershell
cd frontend
npm.cmd run typecheck
npm.cmd run lint
npm.cmd run build
npm.cmd run test
npm.cmd run test:e2e
cd ..
.venv\Scripts\ruff.exe format --check src/evidenceos
.venv\Scripts\ruff.exe check src/evidenceos
.venv\Scripts\mypy.exe --strict src/evidenceos
.venv\Scripts\pytest.exe -q --basetemp=.pytest-p13 tests/unit tests/integration
docker compose config --quiet
.venv\Scripts\python.exe scripts/scan_secrets.py
```

The browser test captures citation, desktop, and 390-pixel screenshots in `frontend/test-results/`. It uses keyboard focus checks. The P13 migration permits append-only review events to be removed only inside an authorized, pending project or version deletion transaction, so reviewed synthetic projects can be deleted without weakening normal review immutability. For interrupted browser runs, `python scripts/p13_cleanup_local.py` previews strictly matched synthetic projects and `python scripts/p13_cleanup_local.py --execute` deletes only those matches.

The backend has no organization administration UI in P13, and the browser test leaves synthetic user and organization identities in the local database after project cleanup. The benchmark screen has no live evaluation service. The held-out lexical result remains below a useful retrieval gate.
