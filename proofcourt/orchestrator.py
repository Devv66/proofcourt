"""Orchestrator: runs one case through the court.

Stages: INTAKE -> INVESTIGATE -> CHALLENGE -> VERDICT -> SEALED.
Investigators run in parallel with a bounded pool; every stage leaves a
trace event so the UI (and judges) can see exactly what happened.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import verdict as verdict_engine
from .agents import AdversaryAgent, InvestigatorAgent
from .ledger import Ledger
from .models import Claim, TraceEvent


class Orchestrator:
    def __init__(self, workspace: str | Path) -> None:
        self.workspace = Path(workspace)
        self.investigator = InvestigatorAgent(self.workspace)
        self.adversary = AdversaryAgent()
        self.ledger = Ledger()
        self.trace: list[TraceEvent] = []

    def _log(self, stage: str, agent: str, message: str, started: float) -> None:
        self.trace.append(
            TraceEvent(
                stage=stage,
                agent=agent,
                message=message,
                duration_ms=(time.time() - started) * 1000,
            )
        )

    def run_case(self, claims: list[Claim]) -> dict:
        started = time.time()
        self._log("INTAKE", "orchestrator", f"{len(claims)} claim(s) received.", started)
        for claim in claims:
            self.ledger.append("claim", claim.to_dict())

        # INVESTIGATE: one investigator task per claim, in parallel.
        started = time.time()
        with ThreadPoolExecutor(max_workers=min(4, max(1, len(claims)))) as pool:
            evidence_lists = list(pool.map(self._investigate_one, claims))
        self._log(
            "INVESTIGATE",
            "investigator",
            f"Evidence gathered for {len(claims)} claim(s).",
            started,
        )

        results = []
        for claim, evidence in zip(claims, evidence_lists):
            # CHALLENGE: adversary speaks before the verdict, always.
            started = time.time()
            challenges = self.adversary.challenge(claim, evidence)
            for challenge in challenges:
                self.ledger.append("challenge", challenge.to_dict())
            self._log(
                "CHALLENGE",
                "adversary",
                f"{len(challenges)} challenge(s) against {claim.id}.",
                started,
            )

            # VERDICT: deterministic rules over the evidence on record.
            decided = verdict_engine.decide(claim, evidence, challenges)
            self.ledger.append("verdict", decided.to_dict())
            results.append(
                {
                    "claim": claim.to_dict(),
                    "evidence": [e.to_dict() for e in evidence],
                    "challenges": [c.to_dict() for c in challenges],
                    "verdict": decided.to_dict(),
                }
            )

        started = time.time()
        chain_ok = self.ledger.verify_chain()
        self._log(
            "SEALED",
            "ledger",
            f"Ledger sealed, chain {'intact' if chain_ok else 'BROKEN'}.",
            started,
        )

        return {
            "results": results,
            "trace": [t.to_dict() for t in self.trace],
            "ledger": self.ledger.entries(),
            "ledger_chain_valid": chain_ok,
        }

    def _investigate_one(self, claim: Claim) -> list:
        evidence = self.investigator.investigate(claim)
        self.ledger.append("evidence", evidence.to_dict())
        return [evidence]
