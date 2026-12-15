"""Tests: the assignment table keeps its optional time columns when a task is marked as done.

These tests need only the core package: no chat window, no API keys, no network.
"""

from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from cbt_chat.assignments import AssignmentStore


class AssignmentColumnsTests(unittest.TestCase):
    def test_time_columns_survive_marking_a_task_done(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "assignments.csv"
            path.write_text(
                "personal_code,task_type,conversation_id,client_card,status,opens_at,time_limit_minutes\n"
                "ABCDEF,RATE,REF-01-H,,pending,2026-12-05 14:00,45\n"
                "ABCDEF,RATE,REF-02-M,,pending,,\n",
                encoding="utf-8",
            )
            store = AssignmentStore(path)
            store.mark_task_done("ABCDEF", "REF-01-H")

            rows = list(csv.DictReader(path.open(encoding="utf-8")))
            self.assertEqual(rows[0]["status"], "done")
            self.assertEqual(rows[0]["opens_at"], "2026-12-05 14:00")
            self.assertEqual(rows[0]["time_limit_minutes"], "45")
            self.assertEqual(rows[1]["opens_at"], "")

    def test_a_table_in_the_old_format_still_reads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "assignments.csv"
            path.write_text(
                "personal_code,task_type,conversation_id,client_card,status\n"
                "ABCDEF,GENERATE,REF-01-H,card_1.txt,pending\n",
                encoding="utf-8",
            )
            task = AssignmentStore(path).load_assignments()[0]
            self.assertEqual(task.opens_at, "")
            self.assertEqual(task.time_limit_minutes, "")


if __name__ == "__main__":
    unittest.main()
