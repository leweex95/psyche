import concurrent.futures
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest

from integrations.n8n.connectors import monitoring_daily_claim as claims


class ClaimTests(unittest.TestCase):
    def test_concurrent_claims_and_next_day(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "claims.db"
            claims.initialize([], path)
            now = datetime(2026, 12, 24, 8, tzinfo=claims.ZONE)

            def attempt(i):
                try:
                    claims.claim("eval-conversation", str(i), path=path, now=now)
                    return 1
                except ValueError:
                    return 0

            with concurrent.futures.ThreadPoolExecutor(12) as pool:
                self.assertEqual(sum(pool.map(attempt, range(1, 31))), 1)
            claims.claim("eval-conversation", "31", path=path, now=now + timedelta(days=1))

    def test_imported_history_blocks_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "claims.db"
            now = datetime(2026, 12, 24, 8, tzinfo=claims.ZONE)
            claims.initialize([("safety-live", int(now.timestamp() * 1000), "42")], path)
            with self.assertRaisesRegex(ValueError, "already_claimed"):
                claims.claim("safety-live", "43", path=path, now=now)

    def test_uninitialized_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "not_initialized"):
                claims.claim("safety-live", "42", path=Path(directory) / "missing.db")

    def test_reservation_prevents_repeat_even_without_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "claims.db"
            claims.initialize([], path)
            now = datetime(2026, 12, 24, 8, tzinfo=claims.ZONE)
            self.assertTrue(claims.available("safety-live", path=path, now=now))
            claims.reserve("safety-live", "ticket", path=path, now=now)
            self.assertFalse(claims.available("safety-live", path=path, now=now))
            with self.assertRaisesRegex(ValueError, "already_claimed"):
                claims.reserve("safety-live", "another", path=path, now=now)
            claims.claim("safety-live", "42", path=path, now=now)
            self.assertTrue(claims.available("safety-live", path=path, now=now + timedelta(days=1)))

    def test_provider_uses_utc_day(self):
        now = datetime(2026, 12, 24, 0, 30, tzinfo=claims.ZONE)
        self.assertEqual(claims.today("provider-daily", now), "2026-12-23")
        self.assertEqual(claims.today("safety-live", now), "2026-12-24")


if __name__ == "__main__":
    unittest.main()
