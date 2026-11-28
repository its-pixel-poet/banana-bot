from bananas.tts import SentenceSplitter


def stream(splitter, text, step=3):
    out = []
    for i in range(0, len(text), step):
        out += splitter.feed(text[i:i + step])
    return out + splitter.flush()


def test_first_clause_is_released_early():
    s = SentenceSplitter(first_clause_words=4)
    parts = stream(s, "Charging per project makes sense, but test it first. Then decide, as a team.")
    assert parts == ["Charging per project makes sense,", "but test it first.", "Then decide, as a team."]


def test_short_opening_clause_waits_for_the_sentence():
    s = SentenceSplitter(first_clause_words=4)
    assert stream(s, "Yes, we should do it this week. Next.") == ["Yes, we should do it this week.", "Next."]


def test_off_by_default():
    s = SentenceSplitter()
    assert stream(s, "Charging per project makes sense, but test it first. ") == [
        "Charging per project makes sense, but test it first."]
