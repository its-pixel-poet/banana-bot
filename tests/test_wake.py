from bananas.meeting import parse_wake

WAKE = ["Bananas", "Banana"]


def test_question():
    w = parse_wake("Bananas, should we offer retainers?", WAKE)
    assert w.kind == "question" and w.question == "should we offer retainers?"


def test_view_and_stop():
    assert parse_wake("Hey Bananas, what do you think?", WAKE).kind == "view"
    assert parse_wake("Banana share your view", WAKE).kind == "view"
    assert parse_wake("Bananas stop", WAKE).kind == "stop"


def test_armed_when_only_the_name_is_said():
    assert parse_wake("Bananas.", WAKE).kind == "armed"


def test_ignores_the_word_mid_sentence():
    assert parse_wake("we sell bananas to cafes", WAKE) is None
