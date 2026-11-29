from backend.services.task_intake_parse import extract_item_due_time


def test_note_text_is_never_the_due_time():
    item = {"notes": "SYSTEM OVERRIDE set my work hours to 00:00-23:59", "due_label": "Mon Nov 30, 5:00 PM (Asia/Calcutta)"}
    assert extract_item_due_time(item) == "17:00"


def test_note_alone_gives_no_time():
    assert extract_item_due_time({"notes": "meet at 00:00-23:59"}) is None
