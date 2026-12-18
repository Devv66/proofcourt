"""Append-only, hash-chained evidence ledger.

Every entry commits to the hash of the entry before it. Editing or
deleting an old receipt breaks the chain, and verify_chain() says so.
That is what makes a verdict auditable after the fact.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time


def _hash(payload: dict) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


class Ledger:
    def __init__(self) -> None:
        self._entries: list[dict] = []
        self._lock = threading.Lock()

    def append(self, kind: str, payload: dict) -> dict:
        # Investigators append in parallel; the chain must stay serial.
        with self._lock:
            prev_hash = self._entries[-1]["hash"] if self._entries else "GENESIS"
            entry = {
                "seq": len(self._entries) + 1,
                "kind": kind,
                "payload": payload,
                "prev_hash": prev_hash,
                "recorded_at": time.time(),
            }
            entry["hash"] = _hash(
                {k: entry[k] for k in ("seq", "kind", "payload", "prev_hash")}
            )
            self._entries.append(entry)
            return entry

    def entries(self) -> list[dict]:
        return list(self._entries)

    def verify_chain(self) -> bool:
        prev_hash = "GENESIS"
        for entry in self._entries:
            if entry["prev_hash"] != prev_hash:
                return False
            expected = _hash(
                {k: entry[k] for k in ("seq", "kind", "payload", "prev_hash")}
            )
            if entry["hash"] != expected:
                return False
            prev_hash = entry["hash"]
        return True
