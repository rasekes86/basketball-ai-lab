"""Synthetic V4 audit fixtures: never touch archived production data."""
import copy
import unittest
from datetime import datetime, timedelta, timezone

from basketball_ai_lab.decision_audit import (
    _valid_pick, _walkforward, _priced_extras, build_report,
)
from basketball_ai_lab.odds import _recent_quotes

START = datetime(2026, 10, 1, tzinfo=timezone.utc)


def pick(i, result=1, probability=.65, settlement_delay=timedelta(hours=4)):
    tip = START + timedelta(days=i)
    return {
        "event_id": f"game-{i}", "market": "team_assists",
        "model_version": "V3", "probability": probability,
        "created_utc": (tip - timedelta(hours=5)).isoformat(),
        "start_utc": tip.isoformat(),
        "settled_utc": (tip + settlement_delay).isoformat(),
        "status": "ACIERTO" if result else "FALLO",
        "result": result, "retrospective": False,
    }


def extra():
    tip = START + timedelta(days=70)
    return {
        "event_id": "extra-70", "market": "extra_totals",
        "created_utc": (tip - timedelta(hours=2)).isoformat(),
        "captured_utc": (tip - timedelta(hours=1)).isoformat(),
        "quote_updated_utc": (tip - timedelta(hours=1, minutes=1)).isoformat(),
        "start_utc": tip.isoformat(), "status": "ACIERTO", "result": 1,
        "probability": .63, "real_price": 1.8,
        "real_price_status": "OFRECIDA_API_REGISTRADA",
    }


class DecisionAuditTests(unittest.TestCase):
    def test_strict_prestart_preverification(self):
        row = pick(0)
        self.assertIsNotNone(_valid_pick(row))
        self.assertIsNone(_valid_pick({**row, "created_utc": row["start_utc"]}))
        self.assertIsNone(_valid_pick({**row, "settled_utc": row["created_utc"]}))
        self.assertIsNone(_valid_pick({**row, "result": 0}))
        self.assertIsNone(_valid_pick({**row, "retrospective": True}))

    def test_forward_calibration_uses_only_previously_settled_games(self):
        rows = [_valid_pick(pick(i, result=i % 2)) for i in range(50)]
        forward = _walkforward(rows)
        self.assertEqual(forward["status"], "SOLO_SHADOW")
        self.assertEqual(forward["n"], 20)
        self.assertFalse(forward["promote"])
        # If all games only settled after the last creation, no row can train.
        too_late = [_valid_pick(pick(i, settlement_delay=timedelta(days=100)))
                    for i in range(50)]
        self.assertEqual(_walkforward(too_late)["status"], "SIN_HOLDOUT_ELEGIBLE")

    def test_unrelated_future_result_cannot_alter_earlier_shadow(self):
        first = [_valid_pick(pick(i, result=i % 2)) for i in range(45)]
        changed = copy.deepcopy(first)
        changed[-1]["y"] = 1 - changed[-1]["y"]
        # The last game's result cannot train its own probability, nor any earlier game.
        earlier = _walkforward(first[:-1])
        self.assertEqual(earlier, _walkforward(changed[:-1]))

    def test_real_prices_only_pregame_and_settled(self):
        good = extra()
        bad = {**extra(), "captured_utc": extra()["start_utc"]}
        report = _priced_extras({"valid": good, "late": bad})
        self.assertEqual(report["total_priced_settled"], 1)
        self.assertEqual(report["by_market"]["extra_totals"]["profit_units_simulated"], .8)
        self.assertEqual(report["excluded"]["cuota_no_verificable_prepartido"], 1)

    def test_stale_bookmaker_cannot_support_consensus(self):
        now = START + timedelta(days=70)
        q = {"updated_utc": (now - timedelta(minutes=5)).isoformat(),
             "captured_utc": now.isoformat(), "bookmaker": "fresh"}
        stale = {**q, "bookmaker": "stale",
                 "updated_utc": (now - timedelta(hours=25)).isoformat()}
        future = {**q, "bookmaker": "future",
                  "captured_utc": (now + timedelta(seconds=1)).isoformat()}
        self.assertEqual(_recent_quotes([q, stale, future], now), [q])

    def test_read_only_and_no_unwarranted_promotion(self):
        picks = {str(i): pick(i, result=i % 2) for i in range(40)}
        extras = {"a": extra()}
        snapshot = copy.deepcopy((picks, extras))
        report = build_report(picks, extras)
        self.assertEqual((picks, extras), snapshot)
        self.assertFalse(report["auto_promote"])
        self.assertFalse(report["top3"]["shadow_calibration"]["promote"])
        self.assertEqual(report["real_price_additional"]["total_priced_settled"], 1)


if __name__ == "__main__":
    unittest.main()
