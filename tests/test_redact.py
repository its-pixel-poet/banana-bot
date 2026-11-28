import pytest

from bananas.redact import Redactor

pytest.importorskip("en_core_web_sm")


@pytest.fixture(scope="module")
def red():
    r = Redactor("en_core_web_sm")
    r.keep("Asha")
    return r


def test_removes_phone_and_names_but_keeps_discord_names(red):
    text = red.redact("Asha spoke to Neha Kapoor, her number is 98765 43210.")
    assert "Asha" in text
    assert "Neha" not in text and "98765" not in text
    assert "<PERSON_" in text and "PHONE" in text


def test_same_person_gets_same_placeholder(red):
    a = red.redact("Call Neha Kapoor tomorrow.")
    b = red.redact("Neha said yes.")
    tag = [t for t in a.split() if t.startswith("<PERSON_")][0].rstrip(".")
    assert tag in b


def test_restore_puts_names_back(red):
    text = red.redact("Email priya.sharma@example.com about it.")
    assert "example.com" not in text
    assert "priya.sharma@example.com" in red.restore(text)
