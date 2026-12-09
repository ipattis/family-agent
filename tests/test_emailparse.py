from familyagent.emailparse import html_to_text, parse_message, strip_quoted_replies

from .conftest import b64, gmail_message

ICS = """BEGIN:VCALENDAR
VERSION:2.0
METHOD:REQUEST
BEGIN:VEVENT
UID:abc-1
SUMMARY:Winter Concert
DTSTART;TZID=America/New_York:20261217T183000
DTEND;TZID=America/New_York:20261217T200000
LOCATION:School Auditorium
END:VEVENT
END:VCALENDAR
"""


def test_plain_body_and_headers():
    doc = parse_message(gmail_message("m1", "Practice moved", "Practice is moved to Thursday at 5pm at Field 3. Bring cleats."))
    assert doc.subject == "Practice moved"
    assert "Field 3" in doc.body
    assert doc.sender.startswith("Coach")


def test_html_only_falls_back():
    msg = gmail_message("m2", "Hi", "x")
    msg["payload"]["parts"] = [{"mimeType": "text/html", "body": {"data": b64("<html><style>p{}</style><p>Picture day <b>Dec 15</b></p></html>")}}]
    doc = parse_message(msg)
    assert "Picture day" in doc.body and "Dec 15" in doc.body and "p{}" not in doc.body


def test_ics_attachment_fetched_and_parsed():
    part = {"mimeType": "text/calendar", "filename": "invite.ics", "body": {"attachmentId": "att1", "size": len(ICS)}}
    doc = parse_message(gmail_message("m3", "Invite", "see invite", extra_parts=[part]), lambda att_id: ICS.encode())
    assert len(doc.ics_events) == 1
    ev = doc.ics_events[0]
    assert ev.summary == "Winter Concert" and ev.start.startswith("2026-12-17T18:30") and not ev.all_day
    assert ev.location == "School Auditorium"


def test_strip_quoted():
    text = "New info here. " * 20 + "\nOn Mon, Dec 7, 2026 at 9:00 AM Coach <c@x.org> wrote:\n> old stuff"
    assert "old stuff" not in strip_quoted_replies(text)


def test_html_to_text_whitespace():
    assert html_to_text("<div>a<br>b</div>").split() == ["a", "b"]
