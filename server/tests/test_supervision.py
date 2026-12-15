"""Session supervision (Dinara's decisions of 11 Dec 2026): «Supervise» and «Take over», one supervisor
per session, and the letters to the team (someone waits; a supervisor is gone). No real mail is sent:
mailer.send is a stand-in that keeps the letters.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from datetime import timedelta
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import main, schedule  # noqa: E402
from cbt_chat.auth import User  # noqa: E402

ANN, BEN = "SPAN22", "SPBE22"   # two team members who may supervise
PEOPLE = {  # participant code -> internal ID
    "SPRA22": "P030-S1-A-EN-EXP-F-CL-T",
    "SPRB22": "P031-S1-A-EN-EXP-F-CL-T",
    "SPRC22": "P032-S1-A-EN-EXP-F-CL-T",
    "SPRD22": "P033-S1-A-EN-EXP-F-CL-T",
    "SPRE22": "P034-S1-A-EN-EXP-F-CL-T",
    "SPRT22": "P930-S1-A-EN-EXP-F-CL-T",  # a test participant (P9xx)
    "SPRU22": "P931-S1-A-EN-EXP-F-CL-T",  # another one
    "SPRF22": "P035-S1-A-EN-EXP-F-CL-T",  # booking and supervising apart (below)
    "SPRG22": "P036-S1-A-EN-EXP-F-CL-T",
}
CONTACTS = {ANN: {"name": "Ann Test", "email": "ann@example.org"},
            BEN: {"name": "Ben Test", "email": "ben@example.org"}}


class SupervisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        participants = main.ASSIGNMENTS_FILE
        participants.parent.mkdir(parents=True, exist_ok=True)
        if not participants.exists():
            participants.write_text("participant_code,session,internal_id\n", encoding="utf-8")
        with participants.open("a", encoding="utf-8") as handle:
            for code, internal_id in PEOPLE.items():
                handle.write(f"{code},1,{internal_id}\n")
        for code in PEOPLE:
            main.progress.set_consent(code, True)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        cls.team = {}
        for code, name in ((ANN, "Ann Test"), (BEN, "Ben Test")):
            main.user_store.upsert_user(operator, code, "TEAM", display_name=name)
            main.user_store.set_initial_password(code, "correct-horse-1", "correct-horse-1")
            client = TestClient(main.app)
            client.post("/api/team/login", json={"code": code, "password": "correct-horse-1"})
            cls.team[code] = client

    def setUp(self) -> None:
        self.letters = []
        self.patches = [
            mock.patch.object(main.mailer, "send", lambda to, subject, body: self.letters.append((to, subject, body))),
            mock.patch.object(main.mailer, "is_configured", lambda: True),
            mock.patch.object(main, "_mail_soon", lambda job: job()),
            mock.patch.object(main, "_supervisor_contacts", lambda: dict(CONTACTS)),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self) -> None:
        for patch in self.patches:
            patch.stop()

    # --- helpers ---
    def _arrive(self, code) -> str:
        """The participant types the code; returns the visit's public id."""
        self.assertEqual(TestClient(main.app).post("/api/login", json={"code": code}).json()["result"], "waiting")
        return next(v.public_id for v in main.visits.values()
                    if v.assignment.participant_code == code and v.ended_at is None)

    def _visit(self, public_id):
        return main._visit_by_public_id(public_id)

    def _tick(self, public_id, now) -> None:
        """One look of the supervision loop, at this visit only (other test files leave visits too)."""
        visit = self._visit(public_id)
        mine = {key: v for key, v in main.visits.items() if v is visit}
        with mock.patch.dict(main.visits, mine, clear=True):
            main._supervision_tick(now)

    def _book(self, code, by) -> None:
        main.schedule_store.book(code, 1, schedule.now() + timedelta(minutes=5), by, CONTACTS[by]["name"], "", kind="open")

    def _events(self, code) -> list[dict]:
        lines = main.EVENTS_FILE.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if json.loads(line)["participant_code"] == code]

    def _row(self, member, public_id) -> dict:
        overview = self.team[member].get("/api/team/overview").json()
        return next(r for r in overview["waiting"] + overview["active"] if r["id"] == public_id)

    # --- «Supervise» and «Take over» ---
    def test_1_two_at_once_one_supervisor(self) -> None:
        public_id = self._arrive("SPRA22")
        barrier = threading.Barrier(2)
        answers = {}

        def click(member):
            barrier.wait()
            answers[member] = self.team[member].post("/api/team/admit", json={"id": public_id})

        threads = [threading.Thread(target=click, args=(m,)) for m in (ANN, BEN)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        codes = sorted(answer.status_code for answer in answers.values())
        self.assertEqual(codes, [200, 409])
        winner = next(m for m, a in answers.items() if a.status_code == 200)
        loser = BEN if winner == ANN else ANN
        self.assertEqual(answers[loser].json(), {"result": "already", "by": CONTACTS[winner]["name"]})
        visit = self._visit(public_id)
        self.assertEqual((visit.admitted_by_code, visit.supervision_round), (winner, 1))
        # the rows: names only, never a personal code (it is a login)
        row = self._row(loser, public_id)
        self.assertEqual((row["supervisor"], row["supervisor_mine"], row["supervisor_here"]),
                         (CONTACTS[winner]["name"], False, True))
        self.assertTrue(self._row(winner, public_id)["supervisor_mine"])
        # the open session names its transcript code (TS-…), as the transcripts will (11 Dec 2026)
        view = self.team[loser].get(f"/api/team/session/{public_id}").json()
        secret = main.load_hmac_secret_key(main.chat_service.project_root)
        self.assertEqual(view["transcript_code"], main.make_transcript_code(PEOPLE["SPRA22"], secret))
        self.assertTrue(view["transcript_code"].startswith("TS-"))
        self.assertNotIn(winner, json.dumps(self.team[loser].get("/api/team/overview").json()))
        # pressing it again yourself is fine
        self.assertEqual(self.team[winner].post("/api/team/admit", json={"id": public_id}).status_code, 200)
        admitted = [e for e in self._events("SPRA22") if e["event"] == "admitted"]
        self.assertEqual(len(admitted), 1)
        self.assertEqual(admitted[0]["supervisor"], CONTACTS[winner]["name"])

    def test_2_take_over(self) -> None:
        public_id = self._arrive("SPRB22")
        self.team[ANN].post("/api/team/admit", json={"id": public_id})
        round_seen = self._row(BEN, public_id)["supervision_round"]
        stale = self.team[BEN].post("/api/team/take-over", json={"id": public_id, "round": round_seen - 1})
        self.assertEqual((stale.status_code, stale.json()["by"]), (409, "Ann Test"))
        taken = self.team[BEN].post("/api/team/take-over", json={"id": public_id, "round": round_seen})
        self.assertEqual(taken.json(), {"result": "taken", "before": "Ann Test"})
        # Ann, with the round she saw before, cannot take it straight back by mistake
        again = self.team[ANN].post("/api/team/take-over", json={"id": public_id, "round": round_seen})
        self.assertEqual((again.status_code, again.json()["by"]), (409, "Ben Test"))
        self.assertTrue(self._row(BEN, public_id)["supervisor_mine"])
        self.assertEqual(self._row(ANN, public_id)["supervisor"], "Ben Test")
        event = [e for e in self._events("SPRB22") if e["event"] == "taken_over"][-1]
        self.assertEqual((event["by"], event["supervisor"], event["before"]), (BEN, "Ben Test", "Ann Test"))

    # --- letters: someone waits ---
    def test_3_waiting_letter_to_the_one_on_duty_once_then_to_everyone(self) -> None:
        self._book("SPRC22", ANN)
        public_id = self._arrive("SPRC22")
        self.assertEqual(self._row(ANN, public_id)["on_duty"], "you")
        self.assertEqual(self._row(BEN, public_id)["on_duty"], "Ann Test")
        now = time.time()
        self._tick(public_id, now)
        self._tick(public_id, now + 10)
        self.assertEqual([to for to, _, _ in self.letters], ["ann@example.org"])
        to, subject, body = self.letters[0]
        self.assertIn("you are on duty", subject)
        self.assertIn("Dear Ann,\n\nA participant has been waiting", body)
        self.assertIn("Kind regards,\nCBT Persona Robot research team", body)
        self.assertIn("https://cbtpersonarobot.com/team.html", body)
        self.assertNotIn("SPRC22", subject + body)  # no participant code in a letter
        self.assertNotIn("P032", subject + body)
        # still waiting after 3 minutes: everyone
        self._tick(public_id, now + 181)
        self._tick(public_id, now + 200)
        self.assertEqual(sorted(to for to, _, _ in self.letters[1:]), ["ann@example.org", "ben@example.org"])
        self.assertIn("waiting for 3 minutes", self.letters[1][1])
        self.assertIn("(Ann Test is on duty)", self.letters[1][2])
        sent = [e for e in self._events("SPRC22") if e["event"] == "mail_sent"]
        self.assertEqual([(e["why"], sorted(e["to"])) for e in sent],
                         [("waiting", ["Ann Test"]), ("waiting_team", ["Ann Test", "Ben Test"])])
        self.assertNotIn("ann@example.org", json.dumps(sent))  # names in the log, never the addresses

    def test_4_nobody_on_duty_everyone_once(self) -> None:
        public_id = self._arrive("SPRD22")
        now = time.time()
        self._tick(public_id, now)
        self._tick(public_id, now + 200)
        self.assertEqual(sorted(to for to, _, _ in self.letters), ["ann@example.org", "ben@example.org"])
        self.assertIn("nobody is on duty", self.letters[0][1])

    def test_5_a_test_participant_writes_only_to_the_one_on_duty(self) -> None:
        nobody = self._arrive("SPRT22")
        now = time.time()
        self._tick(nobody, now)
        self._tick(nobody, now + 200)
        self.assertEqual(self.letters, [])
        self._book("SPRU22", BEN)
        booked = self._arrive("SPRU22")
        self._tick(booked, now)
        self._tick(booked, now + 200)
        self.assertEqual([to for to, _, _ in self.letters], ["ben@example.org"])

    def test_6_the_sandbox_and_tasks_never_write(self) -> None:
        visit = self._visit(self._arrive("SPRE22"))
        self.assertTrue(main._is_study_visit(visit))
        for name in ("sandbox", "task"):
            with mock.patch.object(visit, name, True):
                self.assertFalse(main._is_study_visit(visit))

    # --- letters: the supervisor is gone ---
    def test_7_lost_supervisor_letter_alert_then_everyone_then_back(self) -> None:
        public_id = self._visit_for_lost()
        visit = self._visit(public_id)
        start = visit.admitted_at
        self._tick(public_id, start + 30)
        self.assertEqual(self.letters, [])
        self._tick(public_id, start + 61)
        self._tick(public_id, start + 70)
        self.assertEqual([to for to, _, _ in self.letters], ["ann@example.org"])
        self.assertIn("your Sessions page is closed", self.letters[0][1])
        alerts = [a["text"] for a in main._alerts_now() if a["key"].startswith(public_id + ":lost")]
        self.assertEqual(alerts, ["SPRE22: the supervisor (Ann Test) has lost the connection. Take over on Sessions → Supervision."])
        # 3 minutes, nobody follows (the persona waits): everyone
        self._tick(public_id, start + 181)
        self._tick(public_id, start + 190)
        self.assertEqual(sorted(to for to, _, _ in self.letters[1:]), ["ann@example.org", "ben@example.org"])
        self.assertIn("A session has no supervisor", self.letters[1][1])
        self.assertIn("(Ann Test)", self.letters[1][2])
        # Ann is back: noted, no more letters
        main.watch_seen[ANN] = start + 195
        self._tick(public_id, start + 196)
        self.assertIsNone(visit.supervisor_lost_at)
        names = [e["event"] for e in self._events("SPRE22")]
        self.assertEqual([n for n in names if n.startswith("supervisor_")], ["supervisor_lost", "supervisor_back"])
        self.assertEqual(len(self.letters), 3)

    def _visit_for_lost(self) -> str:
        public_id = next(v.public_id for v in main.visits.values()
                         if v.assignment.participant_code == "SPRE22" and v.ended_at is None)
        self.team[ANN].post("/api/team/admit", json={"id": public_id})
        self._visit(public_id).mailed.clear()
        return public_id

    def test_9_the_schedule_sub_tab_keeps_your_sessions_supervised(self) -> None:
        main.watch_seen.pop(BEN, None)
        self.assertEqual(self.team[BEN].get("/api/team/here").json(), {"result": "ok"})
        self.assertAlmostEqual(main.watch_seen[BEN], time.time(), delta=5)
        self.assertEqual(TestClient(main.app).get("/api/team/here").status_code, 401)  # not logged in

    def test_8_a_letter_that_cannot_go_is_a_problem(self) -> None:
        def broken(to, subject, body):
            raise OSError("mailbox down")

        public_id = self._arrive("SPRD22") if not any(
            v.assignment.participant_code == "SPRD22" and v.ended_at is None for v in main.visits.values()) else next(
            v.public_id for v in main.visits.values() if v.assignment.participant_code == "SPRD22" and v.ended_at is None)
        visit = self._visit(public_id)
        visit.mailed.clear()
        with mock.patch.object(main.mailer, "send", broken):
            self._tick(public_id, time.time())
        self.assertTrue(any(p["kind"] == "mail_failed" and p["participant_code"] == "SPRD22" for p in main.problems))
        failed = [e for e in self._events("SPRD22") if e["event"] == "mail_failed"]
        self.assertEqual(sorted(failed[-1]["to"]), ["Ann Test", "Ben Test"])



    # --- 11 Dec 2026: anyone books; each slot has its own supervisor; the letter goes to the supervisor ---
    def _slot(self, member, code) -> dict:
        return next(s for s in self.team[member].get("/api/team/schedule").json()["slots"] if s["participant_code"] == code)

    def test_b1_ann_books_for_ben_and_the_letter_goes_to_ben(self) -> None:
        view = self.team[ANN].get("/api/team/schedule").json()
        ben = next(p for p in view["supervisors"] if p["name"] == "Ben Test")
        self.assertNotIn(BEN, json.dumps(view["supervisors"]))  # labels, never personal codes
        when = schedule.now() + timedelta(minutes=5)
        booked = self.team[ANN].post("/api/team/schedule/book", json={
            "participant_code": "SPRF22", "day": when.strftime("%Y-%m-%d"), "time": when.strftime("%H:%M"),
            "supervisor": ben["id"]}).json()
        self.assertEqual(booked["result"], "booked")
        self.assertEqual((booked["slot"]["booked_by_name"], booked["slot"]["supervisor_name"], booked["slot"]["mine"]),
                         ("Ann Test", "Ben Test", False))
        self.assertTrue(self._slot(BEN, "SPRF22")["mine"])
        # Ben hears that Ann made him the supervisor (11 Dec 2026)
        self.assertEqual([(to, subject) for to, subject, _ in self.letters],
                         [("ben@example.org", "CBT site: You supervise a session now")])
        self.letters.clear()
        # moving it does not make Ann the supervisor
        later = when + timedelta(minutes=10)
        main.schedule_store.move(booked["slot"]["id"], later.replace(second=0, microsecond=0), "TEST", "Test")
        self.assertEqual(self._slot(ANN, "SPRF22")["supervisor_name"], "Ben Test")
        # the participant comes: the letter goes to Ben, and his row says «you are on duty»
        public_id = self._arrive("SPRF22")
        self.assertEqual(self._row(BEN, public_id)["on_duty"], "you")
        self._tick(public_id, time.time())
        self.assertEqual([to for to, _, _ in self.letters], ["ben@example.org"])
        self.assertIn("You are the supervisor of this session", self.letters[0][2])

    def test_b2_nobody_yet_then_i_will_supervise_first_one_wins(self) -> None:
        when = schedule.now() + timedelta(hours=3)
        booked = self.team[ANN].post("/api/team/schedule/book", json={
            "participant_code": "SPRG22", "day": when.strftime("%Y-%m-%d"), "time": when.strftime("%H:%M"),
            "supervisor": ""}).json()
        self.assertEqual((booked["slot"]["supervisor_name"], booked["slot"]["supervisor_id"]), ("", ""))
        slot_id = booked["slot"]["id"]
        first = self.team[BEN].post("/api/team/schedule/supervisor", json={"id": slot_id, "supervisor": "me", "expected": ""})
        self.assertEqual((first.json()["result"], first.json()["slot"]["supervisor_name"]), ("set", "Ben Test"))
        late = self.team[ANN].post("/api/team/schedule/supervisor", json={"id": slot_id, "supervisor": "me", "expected": ""})
        self.assertEqual((late.status_code, late.json()["by"]), (409, "Ben Test"))
        # Ann takes it on purpose (she saw Ben), then gives it up
        seen = self._slot(ANN, "SPRG22")["supervisor_id"]
        taken = self.team[ANN].post("/api/team/schedule/supervisor", json={"id": slot_id, "supervisor": "me", "expected": seen})
        self.assertEqual(taken.json()["slot"]["supervisor_name"], "Ann Test")
        mine = self._slot(ANN, "SPRG22")["supervisor_id"]
        given = self.team[ANN].post("/api/team/schedule/supervisor", json={"id": slot_id, "supervisor": "", "expected": mine})
        self.assertEqual(given.json()["slot"]["supervisor_name"], "")
        history = [h for h in self.team[ANN].get("/api/team/schedule").json()["history"]
                   if h["participant_code"] == "SPRG22" and h["what"] == "supervisor"]
        self.assertEqual([(h["by"], h["supervisor"]) for h in history][::-1],
                         [("Ben Test", "Ben Test"), ("Ann Test", "Ann Test"), ("Ann Test", "")])
        self.assertEqual(self.team[ANN].post("/api/team/schedule/supervisor", json={
            "id": slot_id, "supervisor": "nonsense", "expected": ""}).status_code, 400)

    def test_b4_my_page_asks_for_a_volunteer(self) -> None:
        slot_id = self._slot(ANN, "SPRG22")["id"]  # nobody supervises it after test_b2
        home = self.team[ANN].get("/api/team/home").json()
        waiting = [s for s in home["need_supervisor"] if s["id"] == slot_id]
        self.assertEqual(len(waiting), 1)
        # the participant's code (how the team knows the person, 11 Dec 2026); the row's number only for condition readers
        self.assertEqual((waiting[0]["code"], waiting[0]["number"], waiting[0]["session"]), ("SPRG22", "P036", 1))  # the core team sees the number (12 Dec 2026)
        self.assertGreaterEqual(self.team[ANN].get("/api/team/overview").json()["without_supervisor"], 1)
        volunteered = self.team[BEN].post("/api/team/schedule/supervisor",
                                          json={"id": slot_id, "supervisor": "me", "expected": ""})
        self.assertEqual(volunteered.json()["result"], "set")
        self.assertFalse(any(s["id"] == slot_id for s in self.team[ANN].get("/api/team/home").json()["need_supervisor"]))

    def test_b3_a_slot_from_before_has_its_booker_as_supervisor(self) -> None:
        old = {"id": "x", "participant_code": "OLD", "session": 1, "start": "2026-12-10T10:00+03:00",
               "booked_by": ANN, "booked_by_name": "Ann Test"}
        self.assertEqual((schedule.supervisor_of(old), schedule.supervisor_name_of(old)), (ANN, "Ann Test"))
        self.assertEqual(schedule.supervisor_of({**old, "supervisor": ""}), "")


class ContactsTests(unittest.TestCase):
    """The addresses: login-letter files and team_contacts.csv; only accounts that may supervise."""

    def test_addresses_of_those_who_may_supervise(self) -> None:
        try:
            key = main.load_hmac_secret_key(main.chat_service.project_root)
        except Exception:  # noqa: BLE001
            self.skipTest("no secret key here")
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        people = {"zz_lead": ("ADMIN", "Lead Person"), "zz_team": ("TEAM", "Team Person"), "zz_rater": ("RATER", "Rater Person")}
        for short, (role, name) in people.items():
            main.user_store.upsert_user(operator, main.make_login_code(short, key), role, display_name=name)
        main.user_store.upsert_user(operator, "ZZHEAD22", "ADMIN", display_name="Head Of Project")  # no short name
        folder = main.DATA_DIR / "data"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "login_letters_zz.csv").write_text(
            "short_name,display_name,email\nZZ_TEAM,Team Person,team@example.org\nzz_rater,Rater Person,rater@example.org\n"
            "zz_nobody,No Account,nobody@example.org\nzz_lead,Lead Person,\n", encoding="utf-8")
        (folder / "team_contacts.csv").write_text(
            "short_name,display_name,email\nzz_lead,Lead Person,lead@example.org\n,head of project,head@example.org\n",
            encoding="utf-8")
        try:
            found = main._supervisor_contacts()
        finally:
            (folder / "login_letters_zz.csv").unlink()
            (folder / "team_contacts.csv").unlink()
        mine = {c["name"]: c["email"] for c in found.values() if c["email"].endswith("@example.org")}
        self.assertEqual(mine, {"Team Person": "team@example.org", "Lead Person": "lead@example.org",
                                "Head Of Project": "head@example.org"})
        self.assertIn(main.make_login_code("zz_lead", key), found)


if __name__ == "__main__":
    unittest.main()


class CategoryTests(unittest.TestCase):
    """11 Dec 2026: the kind of a conversation on the Sessions page (a calibration is not «sandbox»)."""

    def _visit(self, internal_id, sandbox=False, task=False):
        from server.participants import Assignment
        return main.Visit(assignment=Assignment(participant_code="CATG22", session=1, internal_id=internal_id),
                          arrived_at=0.0, public_id="c", sandbox=sandbox, task=task)

    def test_every_kind(self) -> None:
        cases = [
            (("P005-S1-B-EN-GUI-M-CL-T",), "pilot", True),
            (("M012-S1-A-TR-EXP-F-CL-V",), "main", True),
            (("P905-S1-B-TR-SUP-F-CL-T",), "test", True),
            (("C017-RU-EXP-M-CL-R", True, True), "calibration", False),
            (("T004-EN-SUP-X-GP-1", True, True), "stage1", False),
            (("REF-02-EN-H", True, True), "ref", False),
            (("TRAINING-03-TR-M", True, True), "training", False),
            (("P950-S1-B-EN-SUP-F-CL-T", True, False), "sandbox", False),
        ]
        for args, category, study in cases:
            with self.subTest(internal_id=args[0]):
                visit = self._visit(*args)
                self.assertEqual(main._category_of(visit), category)
                row = main._row(visit, time.time())
                self.assertEqual((row["category"], row["study"]), (category, study))
                self.assertEqual(row["category_label"], main.CATEGORY_LABELS[category])
                # a task shows its transcript code, as on the Tasks tab and the player's My page
                if visit.task:
                    secret = main.load_hmac_secret_key(main.chat_service.project_root)
                    self.assertEqual(row["label"], main.make_transcript_code(visit.assignment.internal_id, secret))
                    self.assertEqual(row["conversation_id"], "")  # hidden unless the member may see conditions
                    self.assertEqual(main._row(visit, time.time(), sees=True)["conversation_id"], args[0])
                else:
                    self.assertEqual((row["label"], row["conversation_id"]), ("CATG22", ""))


class UnstartedTaskTests(unittest.TestCase):
    """11 Dec 2026: a team task opened but not written in says so, and leaves Sessions after 30 minutes."""

    def test_opened_task(self) -> None:
        from server.participants import Assignment
        visit = main.Visit(assignment=Assignment(participant_code="UNST22", session=1, internal_id="TRAINING-08-RU-M"),
                           arrived_at=time.time(), public_id="unstarted", sandbox=True, task=True, admitted_at=time.time())
        self.assertTrue(main._row(visit, time.time())["task_unstarted"])
        key = "unstarted-task-test"
        main.visits[key] = visit
        team = TestClient(main.app)
        operator = User(personal_code="OPERATOR", role="ADMIN", display_name="test")
        main.user_store.upsert_user(operator, "UNAD22", "ADMIN", display_name="Unstarted Admin")
        main.user_store.set_initial_password("UNAD22", "correct-horse-1", "correct-horse-1")
        team.post("/api/team/login", json={"code": "UNAD22", "password": "correct-horse-1"})
        try:
            ids = lambda: [r["id"] for r in team.get("/api/team/overview").json()["active"]]
            self.assertIn("unstarted", ids())
            visit.arrived_at = time.time() - main.UNSTARTED_TASK_SECONDS - 5
            self.assertNotIn("unstarted", ids())
            visit.started_at = visit.participant_seen = time.time()  # someone writes on an open page: running again
            self.assertIn("unstarted", ids())
        finally:
            del main.visits[key]
