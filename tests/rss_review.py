"""Historical pilot evidence checks, isolated from the application and its CLI."""
from collections import Counter
import hashlib
import json

from pydantic import BaseModel, ConfigDict, Field


def fingerprint(plan):
    data = json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


class Review(BaseModel):
    # This pilot permits one explained skip. A normal audit never loads a review.
    model_config = ConfigDict(extra="forbid", strict=True)
    plan_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    window_start: int
    unavailable: tuple[int, int]
    # Service ID, last good collection, first failure, recovery (Unix seconds).
    timeouts: list[tuple[int, int, int, int]] = Field(min_length=1, max_length=11)

    def verify(self, c, plan, stamp, expected, records):
        """Check evidence in the same SQLite transaction as the activation gate."""
        start = plan["since"]
        if fingerprint(plan) != self.plan_sha256:
            return False
        if not (start + 12 * 3600 <= self.window_start <= stamp < self.window_start + 3600):
            return False
        target, due = self.unavailable
        first = [slot for slot in expected if slot[1] < self.window_start]
        if (len(first) != 96 or self.unavailable not in first
                or any(expected[slot] != "Would run" for slot in first)
                or plan["rules"][str(target)]["kind"] != "Sonarr"):
            return False

        ids = json.dumps(list(map(int, plan["rules"])))
        gaps = c.execute("""SELECT service,at,until FROM gaps
            WHERE service IN (SELECT value FROM json_each(?))
            AND (until IS NULL OR until>=?)""", (ids, start))
        if Counter(map(tuple, gaps)) != Counter((s, a, end) for s, a, _, end in self.timeouts):
            return False

        incidents = c.execute("""SELECT i.service,i.opened,i.closed,d.reason
            FROM incidents i LEFT JOIN incident_details d ON d.incident=i.id
            WHERE i.service IN (SELECT value FROM json_each(?))
            AND i.code='Service unavailable' AND (i.closed IS NULL OR i.closed>=?)""", (ids, start))
        if Counter(map(tuple, incidents)) != Counter(
                (s, opened, end, "Connection timed out") for s, _, opened, end in self.timeouts):
            return False

        if len(set(self.timeouts)) != len(self.timeouts):
            return False
        if any(not start <= a <= opened < end < self.window_start
               for _, a, opened, end in self.timeouts):
            return False

        # A previous release checked just the due service. Reject any other
        # decision made during an outage of any selected service.
        affected = [(r["service"], r["due"]) for r in records
                    if any(opened <= r["seen"] < end for _, _, opened, end in self.timeouts)]
        return affected == [self.unavailable] and any(
            s == target and opened <= due <= r["seen"] < end
            for s, _, opened, end in self.timeouts
            for r in records if (r["service"], r["due"]) == self.unavailable
        )
