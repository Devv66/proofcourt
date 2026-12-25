# ProofCourt

AI agents report "tests pass", "bug fixed", "production ready" all day.
Some of those claims are true. Some are not. ProofCourt puts each claim on
trial instead of taking the agent's word for it.

An extractor turns a report into structured claims. Investigator agents
gather evidence by running real checks. An adversary agent tries to knock
each claim down. A deterministic verdict engine then decides:
`VERIFIED`, `REFUTED`, `INCONCLUSIVE`, or `UNTESTED`.

An LLM may help propose checks for pasted text. It never gathers evidence
and it never judges. The same evidence always produces the same verdict,
and a claim with no evidence cannot come out verified.

Every claim, evidence item, challenge, and verdict is appended to a
hash-chained ledger. Each entry commits to the hash of the entry before
it, so editing an old receipt breaks the chain and `verify_chain()`
reports it. A verdict without receipts is not possible in this design.

## The demo case

The bundled demo runs four claims against a small calculator project:

1. "All unit tests in the demo project pass." — checked by actually
   running the test suite.
2. "Division by zero is handled in the calculator." — checked by looking
   for the handling code in the source. It is not there.
3. "The project is fully documented for every user." — a README match
   exists, but the adversary flags the sweeping wording against one
   narrow text match.
4. "The system is production ready and bug free." — no testable check is
   attached, so the court refuses to guess.

The expected spread is one of each verdict. The point of the demo is that
the system does not rubber-stamp: two of the four claims do not survive,
and one is honestly left untested.

## Run it

Python 3.10 or newer. No dependencies, nothing to install.

```bash
python -m proofcourt            # demo case in the terminal
python -m proofcourt.server     # web UI + API on http://localhost:8000
python -m unittest discover -s tests
```

The test suite currently contains 20 tests covering the ledger,
verdict rules, exact command allowlist, refused-command verdict,
server input validation, UI escaping, rate limiting, and the end-to-end demo case.

Set `PORT` to change the server port (hosting platforms usually inject
it). Open the UI, run the demo case, or paste an agent report and see
which of its claims can actually be tested.

## API

- `GET /api/health` — liveness probe
- `GET /api/demo` — run the bundled case; returns verdicts, the agent
  trace, and the ledger receipts
- `POST /api/verify` — `{"claims": [{"text": "...", "check": {...}}]}`
  for structured claims, or `{"text": "pasted agent report"}` for raw text

Check kinds:

- `command` — run one of the exact allowlisted test-runner commands, expect exit code 0
- `file_exists` — a file inside the workspace must exist
- `file_contains` — a file inside the workspace must contain given text

## Architecture

```
claims -> Extractor -> Orchestrator -> Investigators (parallel checks)
                                  \-> Adversary (overclaim challenges)
                                  \-> Ledger (hash-chained receipts)
                                  \-> Verdict engine (deterministic)
       -> Web UI / JSON API / CLI
```

- `proofcourt/agents.py` — Extractor, Investigator, Adversary.
- `proofcourt/orchestrator.py` — case stages INTAKE, INVESTIGATE,
  CHALLENGE, VERDICT, SEALED; investigators run in a bounded thread
  pool; every stage leaves a trace event.
- `proofcourt/verdict.py` — the verdict rules. Pure functions over
  evidence and challenges. No model sits in this file.
- `proofcourt/ledger.py` — append-only, hash-chained receipts with
  tamper detection.
- `proofcourt/server.py` — standard-library HTTP server, JSON API, and
  the single-page UI in `static/index.html`.

More detail in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Guardrails

- Commands must match an exact allowlisted shape:
  `python -m unittest` or `python -m unittest discover -s tests`
  (`python3` and the running interpreter are also accepted). Extra
  arguments are refused, recorded as evidence, and leave the claim
  `UNTESTED` rather than refuting it.
- Malformed API input returns a JSON `400` response. Dynamic claim,
  evidence, challenge, and trace text is HTML-escaped before it is
  rendered in the web UI.
- File checks are jailed to the demo workspace; paths that escape it
  are refused.
- Each check has a timeout and an output cap. The API caps request
  body size.
- `/api/demo` and `/api/verify` are rate limited per client address
  (token bucket, burst 10, 10/minute refill, `429` with `Retry-After`;
  tune with `PROOFCOURT_RATE_BURST` / `PROOFCOURT_RATE_PER_MINUTE`). It is
  a single-process guard: behind multiple workers each worker limits
  separately, which still bounds abuse.
- No accounts, no database, no third-party packages. The whole system
  is Python standard library plus one HTML page, so it runs on a small
  free-tier host and on a low-spec laptop.

## Optional LLM extractor

If `PROOFCOURT_LLM_API_KEY` is set (with optional
`PROOFCOURT_LLM_BASE_URL` and `PROOFCOURT_LLM_MODEL`), the extractor
asks an OpenAI-compatible model to propose check specs for pasted
claims. If the call fails, the system falls back to deterministic mode
and claims without checks stay `UNTESTED`. Without a key everything
still runs; the demo does not need one. Evidence and verdicts never
come from a model either way.

Do not set an LLM key on a public deployment unless you accept that
visitors can spend it. The public demo is meant to run keyless.

## Honest limitations

- One check per claim. A claim that needs three kinds of evidence is
  only as strong as its single check, and the adversary knows it.
- Three check kinds only: test-runner command, file exists, file
  contains. No HTTP checks, no GitHub integration, no arbitrary shell —
  the last one is a deliberate guardrail, not an oversight.
- Pasted text without an LLM key produces claims with no checks, which
  end `UNTESTED`. That is the honest outcome, but it means the
  paste-a-report flow is only as useful as the checks attached to it.
- The ledger lives in memory for the duration of a case. Receipts are
  returned with the result and the chain can be verified, but nothing
  is persisted across restarts yet.
- File checks run against the bundled demo workspace, not against a
  user's own repository. Pointing ProofCourt at a real repo is the
  obvious next step and is not built yet.
- The adversary's overclaim detection is word-based. It catches
  sweeping wording backed by narrow evidence; it does not understand
  semantics.

## Disclosure

Built fresh in December 2026 for the Zyrelyx Global AI Hackathon, inside
the 1-31 December build window. The concept is inspired by
evidence-first verification workflows the author has explored before;
no earlier code was copied into this repository. Standard library only,
no third-party code to credit. The optional LLM extractor talks to
whatever OpenAI-compatible endpoint the operator configures.

## Portfolio status

ProofCourt is maintained as a portfolio project. It is not submitted to
the Zyrelyx hackathon: the prize was confirmed as infrastructure credits,
not cash, so it stays a public demo and codebase rather than a competition
entry. A walkthrough video pack (script, shot list, thumbnail text) is in
[docs/VIDEO-PACK.md](docs/VIDEO-PACK.md); screenshots captured from the
real local UI are in `screenshots/`.
