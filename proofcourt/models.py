"""Core data types for ProofCourt.

A claim is a statement someone (a human or an AI agent) wants trusted.
Evidence is what an investigator actually observed. A verdict is only
ever derived from evidence, never from the claim itself.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@dataclass
class CheckSpec:
    """How a claim can be tested against reality.

    kind:
      - "command": run an allowlisted command, expect exit code 0
      - "file_exists": a file inside the workspace must exist
      - "file_contains": a file inside the workspace must contain text
    """

    kind: str
    target: str
    expect: str = ""

    def to_dict(self) -> dict:
        return {"kind": self.kind, "target": self.target, "expect": self.expect}

    @classmethod
    def from_dict(cls, data: dict) -> "CheckSpec":
        return cls(
            kind=str(data.get("kind", "")),
            target=str(data.get("target", "")),
            expect=str(data.get("expect", "")),
        )


@dataclass
class Claim:
    text: str
    check: CheckSpec | None = None
    source: str = "user"
    id: str = field(default_factory=lambda: _new_id("CLM"))
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "text": self.text,
            "source": self.source,
            "check": self.check.to_dict() if self.check else None,
            "created_at": self.created_at,
        }


@dataclass
class Evidence:
    claim_id: str
    agent: str
    summary: str
    passed: bool
    detail: str = ""
    id: str = field(default_factory=lambda: _new_id("EVD"))
    observed_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "claim_id": self.claim_id,
            "agent": self.agent,
            "summary": self.summary,
            "passed": self.passed,
            "detail": self.detail[:2000],
            "observed_at": self.observed_at,
        }


@dataclass
class Challenge:
    """An adversary's attempt to knock a claim down."""

    claim_id: str
    reason: str
    severity: str  # "fatal" | "weakening"
    id: str = field(default_factory=lambda: _new_id("CHL"))

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "claim_id": self.claim_id,
            "reason": self.reason,
            "severity": self.severity,
        }


@dataclass
class Verdict:
    claim_id: str
    status: str  # VERIFIED | REFUTED | INCONCLUSIVE | UNTESTED
    reason: str
    receipt_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "claim_id": self.claim_id,
            "status": self.status,
            "reason": self.reason,
            "receipt_ids": self.receipt_ids,
        }


@dataclass
class TraceEvent:
    stage: str
    agent: str
    message: str
    at: float = field(default_factory=time.time)
    duration_ms: float = 0.0

    def to_dict(self) -> dict:
        return {
            "stage": self.stage,
            "agent": self.agent,
            "message": self.message,
            "at": self.at,
            "duration_ms": round(self.duration_ms, 2),
        }
