from datetime import date

import pytest

from familyagent.config import Settings
from familyagent.digest import build_digest
from familyagent.extractor import Extracted
from familyagent.school import check_item, pupils, valid_intro

from .conftest import FakeLLM, gmail_message, ob
from .test_engine import FUTURE, make_engine

CONTEXT = """Sam age 6 in year 1 at Oak Primary
Alex age 7 in year 3 at Oak Primary
Jo age 3 at Preschool"""
SERVICE = ob("Christmas service", FUTURE, child="Samuel", organization="Oak Primary School",
             notes="Year 3 and 4 only; parents and carers welcome.",
             action_required="Check if in Year 3 or 4 before attending")


def settings():
    return Settings(children=["Sam (Samuel)", "Alex", "Jo"], family_context=CONTEXT)


def test_scan_corrects_wrong_child_before_sync_and_deduplication():
    eng, db, _, cal, llm, _ = make_engine(
        [gmail_message("m", "Service", "Years 3 and 4 only")],
        [{"relevant": True, "obligations": [SERVICE]}],
    )
    s = db.get_settings()
    s.children, s.family_context = settings().children, CONTEXT
    db.save_settings(s)
    assert eng.scan_all()["created"] == 1
    system, user = llm.prompts[0]
    assert "Never infer one from the other" in system["content"]
    assert CONTEXT in user["content"]
    event = cal.events_store["ev1"]
    assert event["summary"] == "Alex: Christmas service"
    assert "Check if" not in event["description"]
    assert eng.apply(Extracted(**SERVICE), None, None, s)[0] == "duplicate"


def test_legacy_digest_corrects_without_writing_and_omits_bad_intro():
    eng, db, *_ = make_engine([], [])
    s = settings()
    row = Extracted(**SERVICE).model_dump(exclude={"action", "existing_id"})
    oid = db.insert_obligation({**row, "status": "approved", "all_day": 1})
    llm = FakeLLM(["Please confirm Sam's Year 3 or 4 before attending."])
    body, _ = build_digest(db, s, llm, today=date.fromisoformat(FUTURE))
    assert "Alex: Christmas service" in body
    assert "Sam" not in body and "Check if" not in body
    assert "Alex: Christmas service" in llm.prompts[0][1]["content"]
    assert db.obligation(oid)["child"] == "Samuel"
    assert eng.known_obligations(date.fromisoformat(FUTURE), s)[0]["child"] == "Alex"


def test_ambiguous_matches_require_review():
    eng, db, *_ = make_engine([], [])
    s = settings()
    s.family_context += "\nLee age 9 in year 4 at Oak Primary"
    _, oid = eng.apply(Extracted(**SERVICE), None, None, s)
    row = db.obligation(oid)
    assert row["status"] == "proposed" and row["child"] is None


def test_update_checks_retained_child_against_new_restriction():
    eng, db, *_ = make_engine([], [])
    s = settings()
    item = Extracted(**{**SERVICE, "notes": "", "action_required": None})
    _, oid = eng.apply(item, None, None, s)
    update = item.model_copy(update=dict(action="update", existing_id=oid, child=None,
                                         notes="Years 2–4 only"))
    eng.apply(update, None, None, s)
    assert db.obligation(oid)["child"] == "Alex"


@pytest.mark.parametrize("changes,expected", [
    ({"organization": "Other School"}, {"child": None, "status": "proposed"}),
    ({"child": "Jo"}, {}),
    ({"child": "Alex"}, {}),
    ({"notes": "Early finish for the whole school."}, {"child": None}),
    ({"notes": "Siblings in Year 3 welcome", "action_required": "Check Year 3 timetable"}, {}),
    ({"title": "Year 3 trip", "notes": ""}, {"child": "Alex"}),
])
def test_school_audiences(changes, expected):
    item = {**SERVICE, "action_required": None, **changes}
    assert check_item(item, pupils(settings())) == expected


@pytest.mark.parametrize("intro", ["Sam's Year 3 trip.", "Alex is 3 years old.", "Samuel is in Year 4."])
def test_bad_intro(intro):
    assert not valid_intro(intro, "Sam: pickup\nAlex: trip", pupils(settings()))
