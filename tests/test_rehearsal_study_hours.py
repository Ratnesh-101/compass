"""
"I study 8pm to 11pm and weekends" is recognised as a study-hours proposal (never applied silently),
past-midnight ranges are capped at 23:59 with a plain note, and anything else stays "not understood".
"""

from __future__ import annotations

import pytest

from backend.services.rehearsal_director import parse_rules
from backend.services.rehearsal_hours import PAST_MIDNIGHT_NOTE, parse_study_hours


@pytest.mark.parametrize(
    "text, start, end, days, add_days, note",
    [
        ("I study 8pm to 11pm and weekends", "20:00", "23:00", [1, 2, 3, 4, 5, 6, 7], None, None),
        ("I'm free from 7pm until 11pm on weekends", "19:00", "23:00", [6, 7], None, None),
        ("my study hours are 6:30pm to 10pm", "18:30", "22:00", None, None, None),
        ("i work 9 to 5", "09:00", "17:00", None, None, None),
        ("I study 8 to 11pm", "20:00", "23:00", None, None, None),
        ("I study 6pm to midnight", "18:00", "23:59", None, None, None),
        ("I study 8pm-1am", "20:00", "23:59", None, None, PAST_MIDNIGHT_NOTE),
        ("I study 7pm to 10pm on weekdays", "19:00", "22:00", [1, 2, 3, 4, 5], None, None),
    ],
)
def test_stated_hours_become_a_proposal(text, start, end, days, add_days, note):
    prop = parse_study_hours(text)
    assert prop is not None
    assert (prop["work_start_time"], prop["work_end_time"], prop["work_days"], prop["add_days"], prop["note"]) == (
        start, end, days, add_days, note)


def test_weekends_too_adds_days_and_merges_with_hours():
    res = parse_rules("I study 8pm to 11pm, weekends too", [])
    assert res.unparsed_fragments == []
    assert res.chips == []
    prop = res.hours_proposal
    assert (prop["work_start_time"], prop["work_end_time"], prop["add_days"]) == ("20:00", "23:00", [6, 7])
    assert prop["label"] == "Study 20:00–23:00, plus Saturday and Sunday"
    # The constraints themselves are untouched: hours are only a proposal.
    assert res.constraints.latest_end_time == "22:00"
    assert res.to_dict()["hours_proposal"]["label"] == prop["label"]


@pytest.mark.parametrize("text", ["I study 9pm to 9pm", "I study 8pm to 11pm except fridays", "I study a lot"])
def test_unclear_hours_are_reported_not_guessed(text):
    res = parse_rules(text, [])
    assert res.hours_proposal is None
    assert res.unparsed_fragments == [text]


def test_restricting_rules_are_unchanged():
    res = parse_rules("nothing after 9pm, no weekends", [])
    assert res.hours_proposal is None
    assert res.constraints.latest_end_time == "21:00"
    assert res.constraints.allow_weekends is False
