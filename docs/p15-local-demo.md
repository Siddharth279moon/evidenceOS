# Local synthetic demo and recording plan

This is a real Docker/React/API journey on loopback. It uses disposable synthetic PDFs and the deterministic test answer provider. It makes no live OpenAI or AWS call. The owner deferred a video for this release; the optional script and capture checklist below are ready if one is made later.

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

Open <http://127.0.0.1:5173>. The ignored `.local-demo/session.json` contains the generated **synthetic** owner, reviewer, and viewer sign-ins and project ID. Keep this file off camera and out of publication. The banner identifies the deterministic test provider. The normal API remains at port 8000; the test-provider demo API is at loopback port 8001.

## Real journey

1. Sign in as the generated owner. Open **Synthetic pressure review**. Upload `.local-demo/pressure-v1.pdf` with title **Synthetic pressure specification** and role **project specification**.
2. Run `python scripts/p15_demo.py process` from the repository root. This waits for PDF parsing, requirement extraction, and indexing. Refresh Documents. Ask **What is the maximum operating pressure?** Inspect the cited page and source. The answer uses the deterministic test provider.
3. Run `python scripts/p15_demo.py version`. This uploads the synthetic 12 bar revision through the real version API and processes it. Refresh Documents and Requirements. The 10 bar and 12 bar requirements form a visible conflict.
4. Sign out and sign in as the generated reviewer. Open Requirements, select the conflict, and record a reviewer decision. The viewer identity can be used to demonstrate read-only access.
5. Open Evaluation. The frozen lexical held-out result is **0/7**. The separately measured local endpoint results are in [the comparison](p15-retrieval-comparison.md). Open the local Grafana dashboard at <http://127.0.0.1:33300>; use only development credentials from `.env.example`, and verify it shows real scrape data before recording it. Grafana scrapes the normal API; do not claim a demo request trace if it is absent.

## Three-minute recording script

| Time | Show and say |
| --- | --- |
| 0:00–0:20 | Real local UI, test-provider banner, and simple architecture. “A revision can invalidate an answer; EvidenceOS keeps sources and review visible.” |
| 0:20–0:50 | Upload the synthetic 10 bar PDF; show version 1 and processing status. Cut only over genuine wait time. |
| 0:50–1:20 | Ask the pressure question and open its citation to the source page. State that the provider is deterministic test code. |
| 1:20–1:50 | Add the 12 bar version; show both revisions and the requirement conflict. |
| 1:50–2:15 | Sign in as reviewer, select the conflict, and record a decision. |
| 2:15–2:40 | Show evaluation: lexical 0/7 held-out; local dense 6.5/7 and fused plus reranked 7/7, with unanswerable retrieval failure visible. |
| 2:40–3:00 | Show real local dashboard data if present, then state the limitation: synthetic cases, local only, no live provider or AWS staging validation. |

## Capture checklist

- [ ] Record the actual React UI backed by local Docker services, with the deterministic-provider banner visible.
- [ ] Use the generated PDFs; show document title, version, query, citation, conflict, reviewer decision, evaluation, and one known failure.
- [ ] Show the dashboard only after verifying real local metrics; never substitute a mock image or claim an absent trace.
- [ ] Hide `.local-demo/session.json`, passwords, tokens, terminal history with credentials, private identifiers, and unrelated browser tabs.
- [ ] Check sound, legibility, duration, and the on-screen “local test provider” label.
- [ ] Place the resulting video URL in the README only after the real recording is reviewed and published.

The [three repository screenshots](assets/) were captured from a browser run with synthetic data. They show real local behavior; no video is claimed for this release.

## Safe cleanup

```powershell
python scripts/p15_demo.py cleanup
docker compose -f docker-compose.yml -f docker-compose.demo.yml stop api-demo
docker compose down
```

Cleanup requests project deletion, removes the local credentials and generated PDFs, and preserves Compose volumes. Empty synthetic user identities and organization remain in the local database; a full volume reset is a separate destructive action and is not part of this demo cleanup.
