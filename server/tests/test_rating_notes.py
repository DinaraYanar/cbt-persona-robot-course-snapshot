"""Tests: the raters' notes (decisions of 2 Dec 2026). A note sits on words selected in one turn,
names one CTRS item, is a draft until "Submit", and only the team reads it. No network.

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import csv
import json
import re
import os
import tempfile
import unittest

# Before the server is imported: it reads this once. The other server tests use the same folder.
os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main  # noqa: E402
from server.deletion import delete_participant_data  # noqa: E402
from cbt_chat.auth import User  # noqa: E402
from cbt_chat.id_crypto import load_hmac_secret_key, make_transcript_code  # noqa: E402

RATER, OTHER_RATER, TEAM = "NRAT22", "NRBT22", "NTEM22"
CONVERSATION = "T091-TR-GUI-F-CL-D"
TURNS = [
    "USER: Merhaba, yarın bir sunumum var ve çok gerginim 😟 gerçekten.",
    "AGENT: Bu gerginliği anlıyorum. Sunum düşündüğünüzde aklınızdan ne geçiyor?",
]


class RatingNoteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        for code, role, name in ((RATER, "RATER", "Rater One"), (OTHER_RATER, "RATER", "Rater Two"),
                                 (TEAM, "TEAM", "Team One")):
            main.user_store.upsert_user(operator, code, role, display_name=name)
            main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
        store = main.chat_service.assignment_store
        store.assignments_file.parent.mkdir(parents=True, exist_ok=True)
        rows = [] if not store.assignments_file.exists() else list(csv.DictReader(store.assignments_file.open(encoding="utf-8")))
        with store.assignments_file.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["personal_code", "task_type", "conversation_id", "client_card", "status"])
            writer.writeheader()
            for row in rows:
                writer.writerow({key: row.get(key, "") for key in writer.fieldnames})
            for code in (RATER, OTHER_RATER):
                writer.writerow({"personal_code": code, "task_type": "RATE", "conversation_id": CONVERSATION,
                                 "client_card": "", "status": "pending"})
        cls.code = make_transcript_code(CONVERSATION, load_hmac_secret_key(main.chat_service.project_root))
        blind = main.chat_service.transcripts_dir / "blind"
        blind.mkdir(parents=True, exist_ok=True)
        head = "=" * 80 + f"\nTRANSCRIPT_CODE: {cls.code}\nLANGUAGE: TR\n" + "=" * 80 + "\n\n"
        (blind / f"{cls.code}.txt").write_text(head + "\n\n".join(TURNS) + "\n", encoding="utf-8")

        cls.rater = TestClient(main.app)
        cls.rater.post("/api/team/login", json={"code": RATER, "password": "correct-horse-1"})
        cls.other = TestClient(main.app)
        cls.other.post("/api/team/login", json={"code": OTHER_RATER, "password": "correct-horse-1"})
        cls.team = TestClient(main.app)
        cls.team.post("/api/team/login", json={"code": TEAM, "password": "correct-horse-1"})

    def _note(self, client, **fields):
        body = {"transcript_code": self.code, "turn": 0, "start": 0, "end": 7, "item": 3, "text": "Warm start."}
        body.update(fields)
        return client.post("/api/team/rate/note", json=body)

    def test_1_a_note_is_kept_with_its_words_from_the_servers_copy(self) -> None:
        self.assertEqual(self.rater.post("/api/team/rate/start").json()["notes"], [])
        text = TURNS[0][len("USER: "):]
        start = text.index("çok")
        end = text.index(" gerçekten") + len(" gerçekten")  # after the emoji: places count characters
        answer = self._note(self.rater, start=start, end=end, item=3, text="Names the feeling.")
        self.assertEqual(answer.status_code, 200)
        note = answer.json()["note"]
        self.assertEqual(note["quote"], text[start:end])
        self.assertEqual((note["speaker"], note["item"]), ("user", 3))
        opened = self.rater.post("/api/team/rate/start").json()
        self.assertEqual([n["id"] for n in opened["notes"]], [note["id"]])

        changed = self._note(self.rater, id=note["id"], start=start, end=end, item=8, text="Key thought.")
        self.assertEqual(changed.json()["note"]["item"], 8)
        self.assertEqual(len(self.rater.post("/api/team/rate/start").json()["notes"]), 1)

    def test_2_a_note_needs_an_item_words_and_text(self) -> None:
        self.assertEqual(self._note(self.rater, item=0).json()["result"], "no_item")
        self.assertEqual(self._note(self.rater, item=12).json()["result"], "no_item")
        self.assertEqual(self._note(self.rater, text="   ").json()["result"], "bad_text")
        self.assertEqual(self._note(self.rater, start=5, end=5).json()["result"], "bad_place")
        self.assertEqual(self._note(self.rater, turn=9).json()["result"], "bad_place")
        self.assertEqual(self._note(self.rater, end=10_000).json()["result"], "bad_place")
        self.assertEqual(self._note(self.rater, transcript_code="TS-OTHER1").status_code, 409)

    def test_3_another_rater_never_sees_my_notes(self) -> None:
        theirs = self.other.post("/api/team/rate/start").json()
        self.assertEqual((theirs["notes"], theirs["comment"]), ([], ""))
        self.assertEqual(self.other.post("/api/team/rate/note/delete",
                                         json={"transcript_code": self.code, "id": "nope"}).json()["result"], "no_note")
        # a rater cannot read the team's page of notes
        self.assertEqual(self.other.get("/api/team/rating-notes").status_code, 403)

    def test_4_the_comment_and_a_deleted_note(self) -> None:
        extra = self._note(self.rater, turn=1, start=0, end=4, item=4, text="Kind.").json()["note"]
        deleted = self.rater.post("/api/team/rate/note/delete", json={"transcript_code": self.code, "id": extra["id"]})
        self.assertEqual(deleted.json()["result"], "deleted")
        self.rater.post("/api/team/rate/comment", json={"transcript_code": self.code, "text": "Good pacing overall."})
        opened = self.rater.post("/api/team/rate/start").json()
        self.assertEqual(opened["comment"], "Good pacing overall.")
        self.assertEqual(len(opened["notes"]), 1)

    def test_5_submit_writes_the_notes_and_the_team_reads_them(self) -> None:
        for item in range(1, main.CTRS_ITEMS + 1):
            self.rater.post("/api/team/rate/score", json={"transcript_code": self.code, "item": item, "score": 4})
        self.rater.post("/api/team/rate/score", json={"transcript_code": self.code, "item": 8, "score": 2})
        # 5 Dec: every item needs a note (a highlighted passage with an explanation) before Submit
        refused = self.rater.post("/api/team/rate/submit", json={"transcript_code": self.code}).json()
        self.assertEqual((refused["result"], refused["missing"]), ("notes_missing", [n for n in range(1, 12) if n != 8]))
        for item in range(1, main.CTRS_ITEMS + 1):
            if item != 8:
                self._note(self.rater, turn=0, start=0, end=7, item=item, text=f"Item {item} because.")
        self.assertEqual(self.rater.post("/api/team/rate/submit", json={"transcript_code": self.code}).json()["result"],
                         "submitted")
        rows = list(csv.DictReader(main.NOTES_FILE.open(encoding="utf-8")))
        mine = [row for row in rows if row["rater_code"] == RATER]
        self.assertEqual([row["kind"] for row in mine], ["note"] * 11 + ["comment"])
        self.assertIn(("8", "Key thought."), {(row["item"], row["text"]) for row in mine})
        drafts = json.loads(main.NOTES_DRAFTS_FILE.read_text(encoding="utf-8"))
        self.assertNotIn(self.code, drafts.get(RATER, {}))  # the draft is gone

        # who reads them (5 Dec): not every team member; a CTRS trainer only TRAINING / REF; the coordinator all
        main.TASK_ASSIGNERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        main.TASK_ASSIGNERS_FILE.write_text("[]", encoding="utf-8")
        self.assertEqual(self.team.get("/api/team/rating-notes").status_code, 403)
        self.assertFalse(self.team.get("/api/team/me").json()["rating_notes"])
        main.TRAINERS_FILE.write_text(json.dumps([TEAM]), encoding="utf-8")
        as_trainer = self.team.get("/api/team/rating-notes").json()
        self.assertEqual(as_trainer["scope"], "training")
        self.assertFalse(any(e["transcript_code"] == self.code for e in as_trainer["submissions"]))  # a study one
        self.assertEqual(self.team.get("/api/team/rating-notes/transcript", params={"code": self.code}).status_code, 403)
        main.TRAINERS_FILE.unlink()
        main.TASK_ASSIGNERS_FILE.write_text(json.dumps([TEAM]), encoding="utf-8")
        seen = self.team.get("/api/team/rating-notes").json()["submissions"]
        rater = next(entry for entry in seen if entry["transcript_code"] == self.code)
        self.assertEqual(rater["rater"], "Rater One")
        self.assertEqual((sorted({n["item"] for n in rater["notes"]})[7], rater["scores"]["8"], rater["comment"]),
                         (8, "2", "Good pacing overall."))
        self.assertNotIn(CONVERSATION, json.dumps(seen))  # the team page names transcripts by code only

        # The rated transcript, one file next to the filled forms: the words marked, the scores, the notes
        rated = (main.RATINGS_DIR / "notes" / f"{self.code}.txt").read_text(encoding="utf-8")
        text = TURNS[0][len("USER: "):]
        quote = text[text.index("çok"):text.index(" gerçekten") + len(" gerçekten")]
        self.assertRegex(rated, r", yarın bir sunumum var ve \[(\d+)>" + re.escape(quote) + r"<\1\]")
        self.assertIn("RATER: Rater One (NRAT22)", rated)
        self.assertIn("   8. Focusing on Key Cognitions or Behaviors: 2", rated)
        self.assertRegex(rated, re.escape('] item 8 Focusing on Key Cognitions or Behaviors · USER, turn 1 · "' + quote + '"'))
        self.assertIn("Good pacing overall.", rated)
        self.assertNotIn(CONVERSATION, rated)

    def test_6_deleting_a_participants_data_deletes_the_notes_on_their_transcript(self) -> None:
        keybook = main.DATA_DIR / "logs" / "id_keybook.json"
        keybook.parent.mkdir(parents=True, exist_ok=True)
        book = json.loads(keybook.read_text(encoding="utf-8")) if keybook.exists() else {}
        book.setdefault("transcripts", {})[self.code] = CONVERSATION
        keybook.write_text(json.dumps(book), encoding="utf-8")
        delete_participant_data(main.DATA_DIR, "ZZNOTE", {CONVERSATION}, by="test")
        rows = list(csv.DictReader(main.NOTES_FILE.open(encoding="utf-8")))
        self.assertFalse([row for row in rows if row["transcript_code"] == self.code])
        self.assertFalse((main.RATINGS_DIR / "notes" / f"{self.code}.txt").exists())


if __name__ == "__main__":
    unittest.main()
