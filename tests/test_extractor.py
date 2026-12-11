from datetime import date
from zoneinfo import ZoneInfo

from familyagent.config import Settings
from familyagent.emailparse import EmailDoc, IcsEvent
from familyagent.extractor import extract, fingerprint, normalize_when
from familyagent.llm import extract_json

from .conftest import FakeLLM, ob

TZ = ZoneInfo("America/New_York")


def doc(**kw):
    base = dict(message_id="m", thread_id="t", subject="s", sender="a@b", to="c@d", date="", body="hello")
    base.update(kw)
    return EmailDoc(**base)


def test_normalize_when():
    assert normalize_when("2026-12-10", False, TZ) == ("2026-12-10", True)
    assert normalize_when("2026-12-10T17:00", False, TZ) == ("2026-12-10T17:00", False)
    assert normalize_when("2026-12-10T22:00:00Z", False, TZ) == ("2026-12-10T17:00", False)
    assert normalize_when("2026-12-10T17:00", True, TZ) == ("2026-12-10", True)
    assert normalize_when("not a date", False, TZ)[0] is None


def test_extract_json_tolerates_thinking_and_fences():
    assert extract_json('<think>hmm {"x":2}</think>\n```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Sure! {"a": [1, 2]} done') == {"a": [1, 2]}


def test_extract_filters_past_and_bad_dates_and_merges_ics():
    llm = FakeLLM([{
        "relevant": True, "summary": "Soccer stuff",
        "obligations": [
            ob("Soccer practice", "2026-12-10T17:00", child="Ava"),
            ob("Old game", "2026-11-01T10:00"),
            ob("Broken", "sometime soon-ish"),
        ],
    }])
    d = doc(ics_events=[IcsEvent("u1", "Winter Concert", "2026-12-17T18:30:00-05:00", "2026-12-17T20:00:00-05:00", False, "Aud", None)])
    res = extract(llm, d, Settings(), [], today=date(2026, 12, 9))
    titles = [o.title for o in res.obligations]
    assert titles == ["Soccer practice", "Winter Concert"]
    concert = res.obligations[1]
    assert concert.start == "2026-12-17T18:30" and concert.end == "2026-12-17T20:00"
    # prompt carries today's date and timezone
    assert "2026-12-09" in llm.prompts[0][1]["content"]


def test_fingerprint_stable():
    assert fingerprint("The Soccer Practice!", "2026-12-10T17:00", "Ava") == fingerprint("soccer practice", "2026-12-10", "ava")
