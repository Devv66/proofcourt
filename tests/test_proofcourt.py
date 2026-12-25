import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from proofcourt.agents import AdversaryAgent, ExtractorAgent, InvestigatorAgent
from proofcourt.ledger import Ledger
from proofcourt.models import CheckSpec, Claim, Evidence
from proofcourt.orchestrator import Orchestrator
from proofcourt.server import (
    MAX_BODY,
    WORKSPACE,
    demo_claims,
    parse_content_length,
    validate_payload,
)
from proofcourt import verdict as verdict_engine


class LedgerTests(unittest.TestCase):
    def test_chain_verifies(self):
        ledger = Ledger()
        ledger.append("claim", {"id": "CLM-1"})
        ledger.append("evidence", {"id": "EVD-1"})
        self.assertTrue(ledger.verify_chain())

    def test_tampering_breaks_chain(self):
        ledger = Ledger()
        ledger.append("claim", {"id": "CLM-1"})
        ledger.append("evidence", {"id": "EVD-1"})
        ledger._entries[0]["payload"]["id"] = "CLM-EDITED"
        self.assertFalse(ledger.verify_chain())


class VerdictTests(unittest.TestCase):
    def setUp(self):
        self.claim = Claim(
            text="Tests pass.",
            check=CheckSpec(kind="command", target="python -m unittest"),
        )

    def test_no_evidence_is_untested(self):
        result = verdict_engine.decide(self.claim, [], [])
        self.assertEqual(result.status, "UNTESTED")

    def test_failed_evidence_refutes(self):
        evidence = [Evidence(self.claim.id, "investigator", "exit 1", False)]
        result = verdict_engine.decide(self.claim, evidence, [])
        self.assertEqual(result.status, "REFUTED")

    def test_passing_evidence_verifies(self):
        evidence = [Evidence(self.claim.id, "investigator", "exit 0", True)]
        result = verdict_engine.decide(self.claim, evidence, [])
        self.assertEqual(result.status, "VERIFIED")

    def test_refused_command_is_untested_not_refuted(self):
        investigator = InvestigatorAgent(WORKSPACE)
        claim = Claim(
            text="Tests pass.",
            check=CheckSpec(
                kind="command",
                target="python -m unittest discover -s ../../outside",
            ),
        )
        evidence = [investigator.investigate(claim)]
        challenges = AdversaryAgent().challenge(claim, evidence)
        result = verdict_engine.decide(claim, evidence, challenges)
        self.assertEqual(result.status, "UNTESTED")


class AgentTests(unittest.TestCase):
    def test_allowlist_refuses_arbitrary_commands(self):
        investigator = InvestigatorAgent(WORKSPACE)
        claim = Claim(
            text="Cleanup done.",
            check=CheckSpec(kind="command", target="rm -rf /"),
        )
        evidence = investigator.investigate(claim)
        self.assertFalse(evidence.passed)
        challenges = AdversaryAgent().challenge(claim, [evidence])
        self.assertTrue(any(c.severity == "fatal" for c in challenges))

    def test_allowlist_requires_exact_command_shape(self):
        investigator = InvestigatorAgent(WORKSPACE)
        refused_targets = (
            "python -m unittest discover -s ../../outside",
            "python -m unittest discover -s tests -v",
            "python -m unittest tests.test_calculator",
            "python -m unittest; echo owned",
        )
        for target in refused_targets:
            with self.subTest(target=target):
                claim = Claim(
                    text="Tests pass.",
                    check=CheckSpec(kind="command", target=target),
                )
                evidence = investigator.investigate(claim)
                self.assertFalse(evidence.passed)
                self.assertIn("refused by allowlist", evidence.summary)

    def test_allowlist_accepts_demo_command(self):
        investigator = InvestigatorAgent(WORKSPACE)
        claim = Claim(
            text="Tests pass.",
            check=CheckSpec(
                kind="command",
                target="python -m unittest discover -s tests",
            ),
        )
        self.assertTrue(investigator.investigate(claim).passed)

    def test_workspace_jail(self):
        investigator = InvestigatorAgent(WORKSPACE)
        claim = Claim(
            text="Secret exists.",
            check=CheckSpec(kind="file_exists", target="../proofcourt/server.py"),
        )
        self.assertFalse(investigator.investigate(claim).passed)

    def test_overclaim_is_weakened(self):
        claim = Claim(
            text="The project is fully documented for every user.",
            check=CheckSpec(kind="file_contains", target="README.md", expect="Install"),
        )
        evidence = [Evidence(claim.id, "investigator", "contains Install", True)]
        challenges = AdversaryAgent().challenge(claim, evidence)
        self.assertTrue(any(c.severity == "weakening" for c in challenges))


class ServerValidationTests(unittest.TestCase):
    def test_content_length_must_be_valid_and_bounded(self):
        self.assertEqual(parse_content_length("12"), 12)
        for raw in (None, "", "abc", "-1", str(MAX_BODY + 1)):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    parse_content_length(raw)

    def test_payload_must_be_object_with_one_input(self):
        for payload in ([], {}, {"claims": [], "text": "Tests pass."}):
            with self.subTest(payload=payload):
                self.assertIsNotNone(validate_payload(payload))

    def test_claims_items_and_fields_are_validated(self):
        invalid_payloads = (
            {"claims": "Tests pass."},
            {"claims": []},
            {"claims": ["Tests pass."]},
            {"claims": [{"text": 123}]},
            {"claims": [{"text": "Tests pass.", "check": "command"}]},
            {
                "claims": [
                    {
                        "text": "Tests pass.",
                        "check": {"kind": "shell", "target": "echo owned"},
                    }
                ]
            },
            {
                "claims": [
                    {
                        "text": "Tests pass.",
                        "check": {"kind": "command", "target": 123},
                    }
                ]
            },
            {
                "claims": [
                    {
                        "text": "File contains text.",
                        "check": {
                            "kind": "file_contains",
                            "target": "README.md",
                            "expect": 123,
                        },
                    }
                ]
            },
            {"text": 123},
            {"text": "   "},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                self.assertIsNotNone(validate_payload(payload))

    def test_valid_payloads_are_accepted(self):
        self.assertIsNone(validate_payload({"text": "All tests pass."}))
        self.assertIsNone(
            validate_payload(
                {
                    "claims": [
                        {
                            "text": "Tests pass.",
                            "check": {
                                "kind": "command",
                                "target": "python -m unittest discover -s tests",
                            },
                        }
                    ]
                }
            )
        )


class FileContainsCapTests(unittest.TestCase):
    def test_match_beyond_read_cap_is_reported_not_silently_missed(self):
        import tempfile

        from proofcourt.agents import FILE_READ_CAP_BYTES

        with tempfile.TemporaryDirectory() as tmp:
            big = Path(tmp) / "big.txt"
            big.write_bytes(b"x" * (FILE_READ_CAP_BYTES + 10) + b"needle")
            claim = Claim(
                id="CLM-CAP",
                text="needle is in big.txt",
                check=CheckSpec("file_contains", "big.txt", "needle"),
            )
            evidence = InvestigatorAgent(Path(tmp)).investigate(claim)
            self.assertFalse(evidence.passed)
            self.assertIn("only the first", evidence.summary)


class UiTests(unittest.TestCase):
    def test_dynamic_text_is_escaped_before_inner_html(self):
        page = (
            Path(__file__).resolve().parent.parent / "static" / "index.html"
        ).read_text()
        self.assertIn("function escapeHtml(value)", page)
        self.assertIn("${escapeHtml(r.claim.text)}", page)
        self.assertIn("${escapeHtml(r.verdict.reason)}", page)
        self.assertIn("${escapeHtml(e.summary)}", page)
        self.assertNotIn("<div>${r.claim.text}</div>", page)
        self.assertNotIn("<p>${r.verdict.reason}</p>", page)


class EndToEndTests(unittest.TestCase):
    def test_demo_case_verdict_spread(self):
        claims = ExtractorAgent().from_structured(demo_claims())
        outcome = Orchestrator(WORKSPACE).run_case(claims)
        statuses = [r["verdict"]["status"] for r in outcome["results"]]
        self.assertEqual(
            statuses, ["VERIFIED", "REFUTED", "INCONCLUSIVE", "UNTESTED"]
        )
        self.assertTrue(outcome["ledger_chain_valid"])


if __name__ == "__main__":
    unittest.main()


class RateLimitTests(unittest.TestCase):
    def test_burst_is_allowed_then_429_with_retry_after(self):
        from proofcourt.server import RateLimiter

        limiter = RateLimiter(burst=3, per_minute=60)
        for _ in range(3):
            allowed, retry = limiter.allow("203.0.113.7", now=1000.0)
            self.assertTrue(allowed)
            self.assertEqual(retry, 0)
        allowed, retry = limiter.allow("203.0.113.7", now=1000.0)
        self.assertFalse(allowed)
        self.assertGreaterEqual(retry, 1)
        # A different client has its own bucket.
        allowed, _ = limiter.allow("203.0.113.8", now=1000.0)
        self.assertTrue(allowed)
        # Tokens refill with time: 60/minute is one per second.
        allowed, _ = limiter.allow("203.0.113.7", now=1001.5)
        self.assertTrue(allowed)

    def test_wsgi_verify_is_rate_limited(self):
        import io
        import json as json_module

        import wsgi
        from proofcourt.server import RATE_LIMITER

        RATE_LIMITER.reset()
        try:
            body = json_module.dumps({"text": "Tests pass."}).encode()
            statuses = []
            retry_headers = []
            for _ in range(12):
                environ = {
                    "REQUEST_METHOD": "POST",
                    "PATH_INFO": "/api/verify",
                    "CONTENT_LENGTH": str(len(body)),
                    "REMOTE_ADDR": "198.51.100.9",
                    "wsgi.input": io.BytesIO(body),
                }
                captured = {}

                def start_response(status, headers):
                    captured["status"] = status
                    captured["headers"] = dict(headers)

                b"".join(wsgi.application(environ, start_response))
                statuses.append(captured["status"])
                retry_headers.append(captured["headers"].get("Retry-After"))
            self.assertTrue(all(s.startswith("200") for s in statuses[:10]), statuses)
            self.assertTrue(statuses[10].startswith("429"), statuses)
            self.assertIsNotNone(retry_headers[10])
        finally:
            RATE_LIMITER.reset()
