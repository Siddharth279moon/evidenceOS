# Local synthetic demo

This is a real Docker/React/API journey on loopback. It uses disposable synthetic PDFs and the deterministic test answer provider. It makes no live OpenAI or AWS call. The reproducible journey and real UI screenshots are the release showcase. No video is part of this release.

## Start

From the repository root in PowerShell, with Docker Desktop running:

```powershell
Copy-Item .env.example .env
python scripts/tasks.py install
docker compose up --build --detach --wait
python scripts/tasks.py migrate
docker compose -f docker-compose.yml -f docker-compose.demo.yml up --detach --build --wait api-demo
python scripts/p15_demo.py prepare
```

The first download/build may take longer than five minutes. In a second terminal:

```powershell
cd frontend
npm ci
$env:EVIDENCEOS_FRONTEND_API_TARGET = 'http://127.0.0.1:8001'
$env:VITE_DEMO_MODE = 'true'
npm run dev
```

Open <http://127.0.0.1:5173>. The ignored `.local-demo/session.json` contains the generated **synthetic** owner, reviewer, and viewer sign-ins and project ID. Keep this file out of publication and screenshots. The banner identifies the deterministic test provider. The normal API remains at port 8000; the test-provider demo API is at loopback port 8001.

## Real journey

1. Sign in as the generated owner. Open **Synthetic pressure review**. Upload `.local-demo/pressure-v1.pdf` with title **Synthetic pressure specification** and role **project specification**.
2. Run `python scripts/p15_demo.py process` from the repository root. This waits for PDF parsing, requirement extraction, and indexing. Refresh Documents. Ask **What is the maximum operating pressure?** Inspect the cited page and source. The answer uses the deterministic test provider.
3. Run `python scripts/p15_demo.py version`. This uploads the synthetic 12 bar revision through the real version API and processes it. Refresh Documents and Requirements. The 10 bar and 12 bar requirements form a visible conflict.
4. Sign out and sign in as the generated reviewer. Open Requirements, select the conflict, and record a reviewer decision. The viewer identity can be used to demonstrate read-only access.
5. Open Evaluation. The frozen lexical held-out result is **0/7**. The separately measured local endpoint results are in [the comparison](p15-retrieval-comparison.md). Open the local Grafana dashboard at <http://127.0.0.1:33300>; use only development credentials from `.env.example`, and verify it shows real scrape data before showing it as evidence. Grafana scrapes the normal API; do not claim a demo request trace if it is absent.

## Local showcase evidence

The [three repository screenshots](assets/) were captured from a browser run with synthetic data. They show the real citation, review, and evaluation UI. The steps above reproduce that workflow. Keep `.local-demo/session.json`, passwords, tokens, private identifiers, and unrelated browser tabs out of any screenshots. Show dashboard data only after verifying that it comes from the running local services.

## Safe cleanup

```powershell
python scripts/p15_demo.py cleanup
docker compose -f docker-compose.yml -f docker-compose.demo.yml stop api-demo
docker compose down
```

Cleanup requests project deletion, removes the local credentials and generated PDFs, and preserves Compose volumes. Empty synthetic user identities and organization remain in the local database; a full volume reset is a separate destructive action and is not part of this demo cleanup.
