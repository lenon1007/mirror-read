from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path

from mirror_read.cli import check_due, validate_main_books_plan
from mirror_read.weread_catalog import encode_weread_book_id


class PipelineRulesTest(unittest.TestCase):
    def test_biweekly_gate_skips_off_week_and_runs_on_due_date(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "书架状态.yaml"
            p.write_text(
                'updated_at: "2026-12-12"\n'
                "schedule_config:\n"
                '  last_run_at: "2026-12-12"\n'
                '  next_due_at: "2026-12-25"\n',
                encoding="utf-8",
            )
            due_off, _ = check_due(p, date(2026, 12, 18))
            self.assertFalse(due_off)
            due_on, _ = check_due(p, date(2026, 12, 25))
            self.assertTrue(due_on)

    def test_validate_main_books_plan_supports_2_plus_optional_slot3(self) -> None:
        self.assertEqual(len(validate_main_books_plan({"main_books": [{"slot": 1}, {"slot": 2}]})), 2)
        self.assertEqual(len(validate_main_books_plan({"main_books": [{"slot": 1}, {"slot": 2}, {"slot": 3}]})), 3)
        self.assertEqual(
            len(validate_main_books_plan({"main_books": [{"slot": 1}, {"slot": 2}, {"slot": 3}, {"slot": 4}]})),
            3,
        )
        with self.assertRaises(ValueError):
            validate_main_books_plan({"main_books": [{"slot": 1}]})

    def test_weread_book_id_encoder_matches_known_slug(self) -> None:
        # Known WeRead bookId "45131069" -> "c073221072b0a53dc07a5de"
        self.assertEqual(encode_weread_book_id("45131069"), "c073221072b0a53dc07a5de")


if __name__ == "__main__":
    unittest.main()
