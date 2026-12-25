"""The agents.

Extractor  - turns raw text or structured input into claims.
Investigator - runs one allowlisted check and reports what it saw.
Adversary  - tries to knock each claim down before any verdict is given.

An LLM may help the extractor when a key is configured. It never touches
evidence or verdicts; those stay deterministic.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

from .models import Challenge, CheckSpec, Claim, Evidence

# Only these exact command shapes may ever run. Extra arguments are not
# accepted: a prefix match would let callers point test discovery outside
# the workspace or add options the court never reviewed. Anything else is
# refused and recorded as evidence, not silently skipped.
ALLOWED_COMMANDS = tuple(
    (interpreter, "-m", "unittest", *tail)
    for interpreter in ("python", "python3", sys.executable)
    for tail in ((), ("discover", "-s", "tests"))
)

OUTPUT_CAP = 4000
CHECK_TIMEOUT_SECONDS = 30
# file_contains reads at most this many bytes; a match beyond the cap is
# reported as not found with the cap named, never silently missed.
FILE_READ_CAP_BYTES = 1_000_000


class ExtractorAgent:
    name = "extractor"

    def from_structured(self, items: list[dict], source: str = "user") -> list[Claim]:
        claims = []
        for item in items:
            check = item.get("check")
            claims.append(
                Claim(
                    text=str(item.get("text", "")).strip(),
                    check=CheckSpec.from_dict(check) if isinstance(check, dict) else None,
                    source=source,
                )
            )
        return [c for c in claims if c.text]

    def from_text(self, text: str, source: str = "user") -> list[Claim]:
        """Split pasted agent output into sentence-sized claims.

        Without a check spec a claim can only end UNTESTED, which is the
        honest outcome: ProofCourt does not guess how to test a sentence.
        With an LLM key configured, the model proposes check specs and
        the deterministic side still decides everything after that.
        """
        sentences = [
            s.strip(" -*\t")
            for s in re.split(r"(?<=[.!])\s+|\n+", text)
            if len(s.strip()) > 12
        ]
        claims = [Claim(text=s, source=source) for s in sentences[:20]]
        if os.environ.get("PROOFCOURT_LLM_API_KEY"):
            self._attach_llm_checks(claims)
        return claims

    def _attach_llm_checks(self, claims: list[Claim]) -> None:
        # Optional path, exercised only when the operator supplies a key.
        # Failure here must never break verification, so it is best-effort.
        base = os.environ.get("PROOFCOURT_LLM_BASE_URL", "https://api.openai.com/v1")
        model = os.environ.get("PROOFCOURT_LLM_MODEL", "gpt-4o-mini")
        prompt = (
            "For each claim, propose one machine check as JSON list of "
            '{"kind": "command"|"file_exists"|"file_contains", "target": str, '
            '"expect": str} or null if untestable. Claims:\n'
            + "\n".join(f"{i}. {c.text}" for i, c in enumerate(claims))
        )
        body = json.dumps(
            {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
            }
        ).encode()
        request = urllib.request.Request(
            base.rstrip("/") + "/chat/completions",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + os.environ["PROOFCOURT_LLM_API_KEY"],
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                data = json.load(response)
            content = data["choices"][0]["message"]["content"]
            specs = json.loads(content[content.index("[") : content.rindex("]") + 1])
            for claim, spec in zip(claims, specs):
                if isinstance(spec, dict):
                    claim.check = CheckSpec.from_dict(spec)
        except Exception:
            pass  # deterministic mode remains; claims stay UNTESTED


class InvestigatorAgent:
    name = "investigator"

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace.resolve()

    def _inside_workspace(self, target: str) -> Path | None:
        path = (self.workspace / target).resolve()
        if self.workspace == path or self.workspace in path.parents:
            return path
        return None

    def investigate(self, claim: Claim) -> Evidence:
        check = claim.check
        if check is None:
            return Evidence(claim.id, self.name, "No check attached.", False)

        if check.kind == "file_exists":
            path = self._inside_workspace(check.target)
            if path is None:
                return Evidence(claim.id, self.name, "Path escapes workspace.", False)
            ok = path.is_file()
            return Evidence(
                claim.id,
                self.name,
                f"File {check.target} {'exists' if ok else 'does not exist'}.",
                ok,
            )

        if check.kind == "file_contains":
            path = self._inside_workspace(check.target)
            if path is None or not path.is_file():
                return Evidence(
                    claim.id, self.name, f"File {check.target} not readable.", False
                )
            with path.open("rb") as handle:
                raw = handle.read(FILE_READ_CAP_BYTES + 1)
            truncated = len(raw) > FILE_READ_CAP_BYTES
            text = raw[:FILE_READ_CAP_BYTES].decode(errors="replace")
            ok = check.expect in text
            note = (
                f" (only the first {FILE_READ_CAP_BYTES} bytes were read)"
                if truncated
                else ""
            )
            return Evidence(
                claim.id,
                self.name,
                f"{check.target} {'contains' if ok else 'does not contain'} "
                f"{check.expect!r}.{note}",
                ok,
            )

        if check.kind == "command":
            return self._run_command(claim, check.target)

        return Evidence(claim.id, self.name, f"Unknown check kind {check.kind!r}.", False)

    def _run_command(self, claim: Claim, target: str) -> Evidence:
        argv = target.split()
        if tuple(argv) not in ALLOWED_COMMANDS:
            return Evidence(
                claim.id,
                self.name,
                f"Command refused by allowlist: {target}",
                False,
            )
        # Normalise "python"/"python3" to the running interpreter so the
        # demo works on hosts where only one of them exists.
        argv[0] = sys.executable
        try:
            proc = subprocess.run(
                argv,
                cwd=self.workspace,
                capture_output=True,
                text=True,
                timeout=CHECK_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            return Evidence(
                claim.id,
                self.name,
                f"Command timed out after {CHECK_TIMEOUT_SECONDS}s: {target}",
                False,
            )
        output = (proc.stdout + proc.stderr)[-OUTPUT_CAP:]
        ok = proc.returncode == 0
        return Evidence(
            claim.id,
            self.name,
            f"Command {target!r} exited {proc.returncode}.",
            ok,
            detail=output,
        )


OVERCLAIM_WORDS = ("all", "every", "always", "never", "fully", "completely", "100%")


class AdversaryAgent:
    name = "adversary"

    def challenge(self, claim: Claim, evidence: list[Evidence]) -> list[Challenge]:
        challenges: list[Challenge] = []
        lowered = claim.text.lower()

        # A sweeping claim backed by one narrow check is weaker than it sounds.
        if any(word in lowered.split() for word in OVERCLAIM_WORDS):
            if claim.check and claim.check.kind == "file_contains":
                challenges.append(
                    Challenge(
                        claim.id,
                        "Sweeping wording, but evidence is a single text match.",
                        "weakening",
                    )
                )

        # Evidence that never actually ran cannot support anything.
        for item in evidence:
            if "refused by allowlist" in item.summary:
                challenges.append(
                    Challenge(
                        claim.id,
                        "The proposed check was refused, so the claim was never tested.",
                        "fatal",
                    )
                )
        return challenges
