from bananas.tts import SentenceSplitter, clean_for_speech


def test_splits_streamed_text_into_sentences():
    sp = SentenceSplitter()
    out = []
    for piece in ["I'd go with a retainer", ". It gives predictable cash. But fifteen", " thousand is too low."]:
        out += sp.feed(piece)
    out += sp.flush()
    assert out == ["I'd go with a retainer.", "It gives predictable cash.", "But fifteen thousand is too low."]


def test_clean_for_speech_drops_markdown():
    assert "*" not in clean_for_speech("**Retainer** is better")
