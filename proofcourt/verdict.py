"""Deterministic verdict rules.

No model sits in this file. The same evidence always produces the same
verdict, and a claim with no evidence can never come out VERIFIED.
"""

from __future__ import annotations

from .models import Challenge, Claim, Evidence, Verdict


def decide(
    claim: Claim,
    evidence: list[Evidence],
    challenges: list[Challenge],
) -> Verdict:
    receipts = [e.id for e in evidence]

    if claim.check is None:
        return Verdict(
            claim.id,
            "UNTESTED",
            "No testable check was attached to this claim, so nothing was run.",
            receipts,
        )
    if not evidence:
        return Verdict(
            claim.id,
            "UNTESTED",
            "No investigator produced evidence for this claim.",
            receipts,
        )

    fatal = [c for c in challenges if c.severity == "fatal"]
    weakening = [c for c in challenges if c.severity == "weakening"]
    passed = [e for e in evidence if e.passed]
    failed = [e for e in evidence if not e.passed]

    # A refused check never ran, so it cannot contradict the claim. This
    # must be decided before failed evidence is treated as a refutation.
    if any("refused by allowlist" in e.summary for e in evidence):
        return Verdict(
            claim.id,
            "UNTESTED",
            "The proposed check was refused by the allowlist, so the claim "
            "was never tested.",
            receipts,
        )
    if failed and not passed:
        return Verdict(
            claim.id,
            "REFUTED",
            "Evidence contradicts the claim: " + failed[0].summary,
            receipts,
        )
    if passed and failed:
        return Verdict(
            claim.id,
            "INCONCLUSIVE",
            "Evidence disagrees with itself; reruns did not settle it.",
            receipts,
        )
    if fatal:
        return Verdict(
            claim.id,
            "INCONCLUSIVE",
            "Evidence passed but the adversary found a fatal gap: " + fatal[0].reason,
            receipts,
        )
    if weakening:
        return Verdict(
            claim.id,
            "INCONCLUSIVE",
            "Evidence passed but is weaker than the claim: " + weakening[0].reason,
            receipts,
        )
    return Verdict(
        claim.id,
        "VERIFIED",
        "Fresh evidence supports the claim and survived adversarial review.",
        receipts,
    )
