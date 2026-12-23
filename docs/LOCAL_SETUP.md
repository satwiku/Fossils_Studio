# Working locally, step by step

Everything runs on your machine. You don't need an API key until you decide you want one: in **local mode** the AI step is answered by a separate Claude Code window.

## 0. What you need (once)
| Tool | Check | Needed from |
|---|---|---|
| Python 3.11+ | `python3 --version` | now |
| git | `git --version` | now |
| VS Code + the Claude Code extension, signed in | open the Claude Code panel | now |
| Node.js 20+ and npm | `node --version` | M7 (the UI) |

If this is a work laptop, confirm with the Product lead or your manager that Claude Code and a public GitHub repo are allowed on it.

## 1. Put the pack in your repo
```
cd ~/path/to/fossils-studio                      # your repo
unzip ~/Downloads/fossils-studio-starter-pack.zip -d .
git add -A && git commit -m "M-1: starter pack"
```
If unzip asks to overwrite an existing `README.md` or `.gitignore`, say no and merge them by hand later.

## 2. Python environment
```
python3 -m venv .venv
source .venv/bin/activate                        # Windows: .venv\Scripts\activate
pip install pytest pyyaml jsonschema
cp .env.example .env                             # keeps LLM_PROVIDER=handoff; leave the API key empty
```

## 3. Get the sample repo onto your machine (once)
```
git clone https://github.com/emilybache/GildedRose-Refactoring-Kata workspace/sources/GildedRose-Refactoring-Kata
git -C workspace/sources/GildedRose-Refactoring-Kata checkout d6407909c73b2ba61bfa7568af0d9bdce1902fd5
```
If `git clone` is blocked, download this ZIP in a browser and unzip it into the same folder:
`https://github.com/emilybache/GildedRose-Refactoring-Kata/archive/d6407909c73b2ba61bfa7568af0d9bdce1902fd5.zip`
(From M2 on, run `python -m scripts.snapshot_repo --repo GR --from-folder workspace/sources/GildedRose-Refactoring-Kata`.)

## 4. Prove the pack works on your machine
```
SNAPSHOT_GR=workspace/sources/GildedRose-Refactoring-Kata pytest -q tests/test_answer_keys.py
# expected: 1 passed   (660 cases, the expected rules match the real code)
```
Windows PowerShell: `$env:SNAPSHOT_GR="workspace/sources/GildedRose-Refactoring-Kata"; pytest -q tests/test_answer_keys.py`

## 5. Build with Claude Code (M0–M3 need no AI key at all)
1. Open the repo in VS Code, then open the Claude Code panel.
2. Paste the box from `docs/history/PASTE_THIS_FIRST.md`. Read its reply.
3. Paste the M0 prompt from `docs/BUILD_PLAN.md`. When it stops: run the acceptance commands yourself, look at the diff, then `git commit -m "M0: ..."`.
4. Repeat for M1, M2 and M3.

## 6. M4 in local mode: the handoff
The extractor agent's work is done by a **separate, clean** Claude Code session, so it never sees the answer key or the rest of the repo.

1. Run:
   ```
   python -m scripts.build_run --repo GR --batch 1
   ```
   It stops, prints the request path (for example `~/fossils-handoff/GR-run-001/request-001.md`), how many files still need the agent, and the exact next step, then exits with code 0.
2. In VS Code: **File → New Window → Open Folder → `~/fossils-handoff/GR-run-001`**. Open the Claude Code panel there (a new chat) and paste:
   ```
   Read request-001.md and follow it exactly. Write only the JSON it asks for to response-001.json in this folder. Don't open any other file.
   ```
3. Back in your repo's terminal:
   ```
   python -m scripts.build_run --resume GR-run-001
   ```
   If it stops again (another file, a retry after a failed evidence check, or an answer that did not match the schema; the new request then lists the errors), repeat step 2 with the new request number.
4. When it prints `completed`, look at `store/generated/GR/rules.md` and `store/generated/GR/coverage.md`.

Every handoff answer is also saved as a test fixture, so `LLM_PROVIDER=fake pytest -q` replays it offline. Later, with an API key, set `LLM_PROVIDER=anthropic` in `.env`. The same commands then run straight through without stopping.

## 7. Run Fossils Studio locally (M6 onward)
Two terminals:
```
uvicorn studio.api.main:app --reload            # API: http://localhost:8000/docs
cd studio/web && npm install && npm run dev      # UI:  http://localhost:5173
```
Log in as `runner1` (Runner), `sme1` (SME Reviewer) or `viewer1` (General). In local mode, Ask shows the matching approved rules instead of a written answer.

## Your daily loop
Paste the next milestone → Claude Code builds and stops → you run its acceptance commands → review the diff → commit.

## Where things live on your disk
| Folder | What's in it |
|---|---|
| your repo | code, docs, agents, skills (committed) |
| `store/` | the Rule Cards and run data. It's its own git repo: `git -C store log --oneline` |
| `workspace/` | the sample repo source and snapshots (not committed) |
| `~/fossils-handoff/` | handoff requests and responses (outside the repo on purpose) |
