# ProofCourt Architecture

```
claims -> Extractor -> Orchestrator -> Investigators (parallel, allowlisted checks)
                                  \-> Adversary (overclaim / untested challenges)
                                  \-> Ledger (append-only, hash-chained receipts)
                                  \-> Verdict engine (deterministic rules)
       -> Web UI / JSON API / CLI
```

## Agents

- **Extractor** (`proofcourt/agents.py`): structured JSON in, or pasted text split
  into claims. Optional LLM check-spec proposals behind an env key; best-effort,
  failure falls back to deterministic mode.
- **Investigator**: runs exactly one check per claim. Commands are allowlisted to
  test-runner shapes, file access is jailed to the workspace, output is capped,
  every check has a timeout. Refused checks become failed evidence, not silence.
- **Adversary**: challenges sweeping wording backed by narrow evidence
  (weakening) and claims whose check never ran (fatal).
- **Verdict engine** (`proofcourt/verdict.py`): pure rules over evidence and
  challenges. Same evidence, same verdict, every time.

## State and audit

The orchestrator (`proofcourt/orchestrator.py`) runs stages
INTAKE -> INVESTIGATE -> CHALLENGE -> VERDICT -> SEALED, records a trace event
per stage, and appends every claim, evidence item, challenge, and verdict to the
ledger (`proofcourt/ledger.py`). Each ledger entry hashes the previous entry,
so editing history breaks `verify_chain()`.

## Guardrails

- Command allowlist; no arbitrary shell.
- Workspace jail for all file checks.
- Per-check timeout (30s) and output cap.
- Request body cap on the API.
- No accounts, no database, no third-party dependencies: the whole system is
  Python standard library and runs on a small free-tier host.
