"""After a reload the session page gets the conversation back, with the pause and stop messages in place."""

from server.main import SAFETY_TAG, Visit, _history_for_page


class FakeChat:
    def __init__(self, history):
        self.history = history


def make_visit(history, human_chat, **extra):
    visit = Visit.__new__(Visit)  # no assignment needed: only the fields used here
    visit.chat = FakeChat(history)
    visit.human_chat = human_chat
    visit.not_shown = set()
    visit.voices = {}
    visit.past_stops = []
    visit.tracker_lines = []
    visit.stop_after_turns = len(history)
    visit.pause_after_turns = len(history)
    visit.paused = False
    visit.stopped_at = None
    visit.stopped_by = ""
    visit.stop_reason = ""
    visit.pause_after_messages = 0
    visit.stop_after_messages = 0
    for key, value in extra.items():
        setattr(visit, key, value)
    return visit


TURNS = [
    {"role": "user", "content": "Hello"},
    {"role": "assistant", "content": "Hi, welcome. " + SAFETY_TAG},
]


def team(text, after=2):
    return {"from": "team", "name": "Sudenaz", "text": text, "after_turns": after}


def test_the_conversation_comes_back_in_order_without_the_tag():
    page = _history_for_page(make_visit(TURNS, []))
    assert [line["who"] for line in page] == ["participant", "persona"]
    assert page[1]["text"] == "Hi, welcome."


def test_a_reply_the_participant_did_not_see_stays_out():
    page = _history_for_page(make_visit(TURNS, [], not_shown={1}))
    assert [line["who"] for line in page] == ["participant"]


def test_the_stop_message_stays_before_the_team_messages_written_after_it():
    visit = make_visit(TURNS, [team("I am here"), team("Take your time")],
                       stopped_at=1.0, stopped_by="Sudenaz", stop_reason="team", stop_after_messages=0)
    page = _history_for_page(visit)
    assert [line["who"] for line in page] == ["participant", "persona", "stop", "team", "team"]
    assert page[2]["name"] == "Sudenaz" and page[2]["reason"] == "team"


def test_a_stop_after_a_pause_comes_after_the_pause_messages():
    visit = make_visit(TURNS, [team("During the pause"), team("After the stop")],
                       stopped_at=1.0, stop_reason="safety", stop_after_messages=1)
    page = _history_for_page(visit)
    assert [line["who"] for line in page] == ["participant", "persona", "team", "stop", "team"]


def test_the_pause_message_comes_back_only_while_paused():
    visit = make_visit(TURNS, [team("Hello from the team")], paused=True, pause_after_messages=0)
    assert [line["who"] for line in _history_for_page(visit)] == ["participant", "persona", "pause", "team"]
    visit.paused = False
    assert "pause" not in [line["who"] for line in _history_for_page(visit)]
