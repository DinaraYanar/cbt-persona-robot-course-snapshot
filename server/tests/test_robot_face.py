"""Tests: the ROS 2 program sets the persona's face (CBT_FACE=robot), and the server steps in when it does not.

Decided 10 Dec 2026: in the pilot the face of the reply is set through ROS (the "emotion" event goes out,
the robot answers with POST /api/robot/face). Nothing else changes: if the robot is down or slow, the
server sets the same face itself after ROBOT_FACE_GRACE_SECONDS, so the face never stays «thinking».

Run from the repository folder:  python -m pytest -q server/tests
"""

from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import Future
from unittest import mock

# Before the server is imported: it reads this once. The other server tests use the same folder.
os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from server import emotion, main  # noqa: E402
from server.participants import Assignment  # noqa: E402

THINKING = emotion.WAITING


def _ready(value) -> Future:
    job = Future()
    job.set_result(value)
    return job


class RobotFaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.visit = main.Visit(
            assignment=Assignment(participant_code="RBTF22", session=1, internal_id="P008-S1-B-TR-GUI-F-CL-T"),
            arrived_at=time.time(),
            public_id=f"robot-face-{self._testMethodName}",
        )
        main.visits[f"cookie-{self._testMethodName}"] = self.visit
        self.robot = TestClient(main.app, client=("127.0.0.1", 50124))
        self.person = TestClient(main.app)
        self.mode = mock.patch.object(main, "FACE_MODE", "robot")
        self.grace = mock.patch.object(main, "ROBOT_FACE_GRACE_SECONDS", 0.2)
        self.mode.start()
        self.grace.start()

    def tearDown(self) -> None:
        self.mode.stop()
        self.grace.stop()
        main.visits.pop(f"cookie-{self._testMethodName}", None)

    def _reply_with(self, face: str, turn: int = 1) -> None:
        """A message went out (thinking), the reply came, the classifier chose `face`."""
        main._set_face(self.visit, THINKING, turn)
        main._emotion_done(self.visit, turn, emotion.Emotion(emotion=face, reason="test"), "A reply.")

    def _post(self, face: str, turn: int | None = None):
        body = {"session": self.visit.public_id, "face": face}
        if turn is not None:
            body["turn"] = turn
        return self.robot.post("/api/robot/face", json=body)

    def test_the_robot_sets_the_face_of_the_reply(self) -> None:
        self._reply_with("warm")
        self.assertEqual(self.visit.face, THINKING)  # the server waits for the robot
        events = [e for e in main.robot_events if e["session"] == self.visit.public_id]
        self.assertEqual(events[-1]["kind"], "emotion")
        self.assertEqual((events[-1]["turn"], events[-1]["emotion"]), (1, "warm"))
        self.assertEqual(self._post("warm", turn=1).json()["result"], "ok")
        self.assertEqual(self.visit.face, "warm")

    def test_when_the_robot_is_silent_the_server_sets_the_same_face(self) -> None:
        self._reply_with("empathic")
        self.assertEqual(self.visit.face, THINKING)
        time.sleep(0.4)
        self.assertEqual(self.visit.face, "empathic")

    def test_the_server_does_not_overrule_the_robot(self) -> None:
        self._reply_with("warm")
        self._post("thoughtful", turn=1)
        time.sleep(0.4)
        self.assertEqual(self.visit.face, "thoughtful")

    def test_a_late_face_for_an_older_turn_is_ignored(self) -> None:
        self._reply_with("warm", turn=1)
        main._set_face(self.visit, THINKING, 2)  # the next message has gone out
        answer = self._post("warm", turn=1).json()
        self.assertEqual(answer["result"], "stale")
        self.assertEqual(self.visit.face, THINKING)
        time.sleep(0.4)  # the fallback of turn 1 does not touch turn 2 either
        self.assertEqual(self.visit.face, THINKING)

    def test_when_no_reply_comes_the_face_stops_thinking_at_once(self) -> None:
        main._set_face(self.visit, THINKING, 1)
        main._set_face(self.visit, "neutral", 1)  # e.g. the safety check stopped the session
        self.assertEqual(self.visit.face, "neutral")

    def _robot_answers_after(self, seconds: float, face: str) -> threading.Thread:
        """A stand-in robot: when the emotion event of turn 1 is out, it posts `face` after `seconds`."""
        def robot() -> None:
            end = time.time() + 3
            while time.time() < end:
                if any(e["session"] == self.visit.public_id and e["kind"] == "emotion" for e in main.robot_events):
                    time.sleep(seconds)
                    self._post(face, turn=1)
                    return
                time.sleep(0.01)
        thread = threading.Thread(target=robot, daemon=True)
        thread.start()
        return thread

    def test_the_robots_face_comes_with_the_reply(self) -> None:
        main.robot_seen_at = time.monotonic()  # the robot is asking for events
        main._set_face(self.visit, THINKING, 1)
        self._robot_answers_after(0.1, "thoughtful")
        start = time.monotonic()
        face = main._face_when_ready(self.visit, _ready(emotion.Emotion(emotion="warm", reason="t")), 1, "A reply.")
        self.assertEqual(face, "thoughtful")
        self.assertLess(time.monotonic() - start, main.FACE_GRACE_SECONDS)

    def test_a_late_robot_never_makes_the_reply_wait_longer(self) -> None:
        main.robot_seen_at = time.monotonic()
        main._set_face(self.visit, THINKING, 1)
        start = time.monotonic()
        with mock.patch.object(main, "ROBOT_FACE_GRACE_SECONDS", 1.5):  # as on the server: longer than the reply's grace
            face = main._face_when_ready(self.visit, _ready(emotion.Emotion(emotion="warm", reason="t")), 1, "A reply.")
        self.assertIsNone(face)  # it comes with /updates
        self.assertLess(time.monotonic() - start, main.FACE_GRACE_SECONDS + 0.1)
        time.sleep(1.0)
        self.assertEqual(self.visit.face, "warm")  # the server's fallback

    def test_when_the_robot_is_down_the_reply_does_not_wait_for_it(self) -> None:
        main.robot_seen_at = time.monotonic() - 10  # no request for events for 10 s
        main._set_face(self.visit, THINKING, 1)
        start = time.monotonic()
        face = main._face_when_ready(self.visit, _ready(emotion.Emotion(emotion="warm", reason="t")), 1, "A reply.")
        self.assertIsNone(face)
        self.assertLess(time.monotonic() - start, 0.1)

    def test_the_robots_requests_for_events_show_it_is_alive(self) -> None:
        main.robot_seen_at = float("-inf")
        self.robot.get("/api/robot/events")
        self.assertLess(time.monotonic() - main.robot_seen_at, 1)
        before = main.robot_seen_at
        self.person.get("/api/robot/events")  # a visitor (refused) does not count
        self.assertEqual(main.robot_seen_at, before)

    def test_in_server_mode_the_face_comes_with_the_reply_as_before(self) -> None:
        with mock.patch.object(main, "FACE_MODE", "server"):
            main._set_face(self.visit, THINKING, 1)
            face = main._face_when_ready(self.visit, _ready(emotion.Emotion(emotion="warm", reason="t")), 1, "A reply.")
            self.assertEqual(face, "warm")

    def test_the_robot_door_stays_closed_to_visitors(self) -> None:
        answer = self.person.post("/api/robot/face", json={"session": self.visit.public_id, "face": "warm"})
        self.assertEqual(answer.status_code, 403)

    def test_in_server_mode_nothing_changes(self) -> None:
        with mock.patch.object(main, "FACE_MODE", "server"):
            self._reply_with("warm")
            self.assertEqual(self.visit.face, "warm")  # at once, without the robot
            self._post("concerned", turn=1)
            self.assertEqual(self.visit.face, "warm")  # the robot cannot change it


class RobotEventNumbersTests(unittest.TestCase):
    """11 Dec 2026: after a restart of the site, ROS (which keeps the last number it saw) gets new events."""

    def test_numbers_go_on_growing_over_a_restart(self) -> None:
        robot = TestClient(main.app, client=("127.0.0.1", 50125))
        # the numbers of this run are bigger than any of an earlier run (they start at its start, in ms)
        self.assertGreater(main._robot_next, int((time.time() - 3600) * 1000))
        from server.participants import Assignment
        visit = main.Visit(assignment=Assignment(participant_code="ROBO22", session=1,
                                                 internal_id="P016-S1-B-EN-SUP-F-CL-T"), arrived_at=0.0, public_id="numbers")
        main._robot_event("thinking", visit)
        newest = main.robot_events[-1]["id"]
        old_run_cursor = 5000  # what ROS kept from the run before the restart
        ids = [e["id"] for e in robot.get(f"/api/robot/events?after={old_run_cursor}").json()["events"]]
        self.assertIn(newest, ids)
        # a number this run has not given yet: everything kept comes again
        ids = [e["id"] for e in robot.get(f"/api/robot/events?after={main._robot_next + 10}").json()["events"]]
        self.assertIn(newest, ids)
        self.assertEqual(robot.get(f"/api/robot/events?after={newest}").json()["events"], [])


class QuietRobotPollTests(unittest.TestCase):
    def test_the_robots_polls_are_left_out_of_the_access_log(self) -> None:
        quiet = main._QuietRobotPolls()

        def record(path: str) -> logging.LogRecord:
            return logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                                     ("127.0.0.1:5000", "GET", path, "1.1", 200), None)

        self.assertFalse(quiet.filter(record("/api/robot/events?after=12")))
        self.assertTrue(quiet.filter(record("/api/participant/message")))
        self.assertTrue(quiet.filter(record("/api/robot/face")))


if __name__ == "__main__":
    unittest.main()
