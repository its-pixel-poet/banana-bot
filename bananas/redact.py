"""Local redaction: strips personal identifiers before any text reaches Claude Code.

Each meeting gets one Redactor. The same original always maps to the same placeholder
(Neha -> <PERSON_1> for the whole meeting), and the mapping never leaves this PC.
Discord names of people in the call, and configured business terms, are kept.
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass

log = logging.getLogger(__name__)
logging.getLogger("tldextract").setLevel(logging.CRITICAL)

# Entities we look for. LOCATION is deliberately left out: cities and countries
# ("Bangalore", "tier-2 cities") matter for business advice and aren't personal.
ENTITIES = [
    "PERSON",
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "CREDIT_CARD",
    "IBAN_CODE",
    "IP_ADDRESS",
    "IN_PAN",
    "IN_AADHAAR",
    "IN_PASSPORT",
    "IN_VOTER",
    "IN_VEHICLE_REGISTRATION",
    "IN_GSTIN",
    "IN_PHONE",
    "UPI_ID",
    "IN_IFSC",
    "BANK_ACCOUNT",
    "STREET_ADDRESS",
    "IN_PIN_CODE",
]

PLACEHOLDER_NAMES = {
    "EMAIL_ADDRESS": "EMAIL",
    "PHONE_NUMBER": "PHONE",
    "IN_PHONE": "PHONE",
    "CREDIT_CARD": "CARD",
    "IBAN_CODE": "BANK_ACCOUNT",
    "IP_ADDRESS": "IP",
    "IN_PIN_CODE": "ADDRESS",
    "STREET_ADDRESS": "ADDRESS",
    "UPI_ID": "UPI",
    "IN_IFSC": "IFSC",
    "ALWAYS_REDACT": "REDACTED",
}

PLACEHOLDER_RE = re.compile(r"<([A-Z_]+)_(\d+)>")

# ---------------------------------------------------------------- spoken numbers

_DIGIT_WORDS = {
    "zero": "0", "oh": "0", "o": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
}
_REPEAT = {"double": 2, "triple": 3}
_NUM_TOKEN = r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|double|triple|\d)"
_NUM_RUN_RE = re.compile(rf"\b{_NUM_TOKEN}(?:[\s,-]+{_NUM_TOKEN}){{3,}}\b", re.IGNORECASE)


def normalize_spoken_numbers(text: str) -> str:
    """'nine eight seven six five double four' -> '9876544'. Only runs of 4+ number words,
    so ordinary speech ("one or two clients") is left alone."""

    def convert(match: re.Match[str]) -> str:
        tokens = re.split(r"[\s,-]+", match.group(0).lower())
        out: list[str] = []
        repeat = 1
        for tok in tokens:
            if tok in _REPEAT:
                repeat = _REPEAT[tok]
                continue
            digit = tok if tok.isdigit() else _DIGIT_WORDS.get(tok)
            if digit is None:
                return match.group(0)
            out.append(digit * repeat)
            repeat = 1
        return "".join(out)

    return _NUM_RUN_RE.sub(convert, text)


# ---------------------------------------------------------------- custom patterns

def _custom_recognizers():
    from presidio_analyzer import Pattern, PatternRecognizer

    return [
        PatternRecognizer(
            supported_entity="IN_PHONE",
            patterns=[
                Pattern("in_mobile", r"(?<!\d)(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)", 0.7),
                Pattern("in_mobile_spaced", r"(?<!\d)[6-9]\d{2}[\s-]\d{3}[\s-]\d{4}(?!\d)", 0.6),
            ],
        ),
        PatternRecognizer(
            supported_entity="IN_PAN",
            patterns=[Pattern("pan_strict", r"\b[A-Z]{3}[ABCFGHJLPT][A-Z]\d{4}[A-Z]\b", 0.8)],
        ),
        PatternRecognizer(
            supported_entity="IN_AADHAAR",
            patterns=[Pattern("aadhaar_spaced", r"(?<!\d)[2-9]\d{3}[\s-]\d{4}[\s-]\d{4}(?!\d)", 0.75)],
            context=["aadhaar", "aadhar", "uid"],
        ),
        PatternRecognizer(
            supported_entity="UPI_ID",
            # name@bank with no dot in the bank part, which separates it from an email.
            patterns=[Pattern("upi", r"\b[\w.\-]{2,64}@[a-zA-Z]{2,32}\b(?!\.)", 0.6)],
        ),
        PatternRecognizer(
            supported_entity="IN_IFSC",
            patterns=[Pattern("ifsc", r"\b[A-Z]{4}0[A-Z0-9]{6}\b", 0.7)],
        ),
        PatternRecognizer(
            supported_entity="BANK_ACCOUNT",
            patterns=[Pattern("acct", r"(?<!\d)\d{9,18}(?!\d)", 0.3)],
            context=["account", "a/c", "acct", "bank", "number", "transfer", "neft", "imps"],
        ),
        PatternRecognizer(
            supported_entity="IN_PIN_CODE",
            patterns=[Pattern("pin", r"(?<!\d)[1-9]\d{2}\s?\d{3}(?!\d)", 0.2)],
            context=["pin", "pincode", "pin code", "postal", "zip", "address"],
        ),
        PatternRecognizer(
            supported_entity="STREET_ADDRESS",
            patterns=[
                Pattern(
                    "street",
                    r"\b(?:no\.?\s*|number\s+|flat\s+|house\s+|plot\s+)?\d{1,5}[a-z]?[,\s]+"
                    r"(?:[A-Z][\w.]*\s+){0,4}"
                    r"(?:road|rd|street|st|lane|marg|nagar|colony|layout|sector|block|cross|main|avenue|apartments?|society)\b",
                    0.6,
                )
            ],
        ),
    ]


@dataclass
class Finding:
    start: int
    end: int
    entity: str
    text: str


class Redactor:
    """One per meeting. Thread-safe; heavy models are shared across meetings."""

    _engine_lock = threading.Lock()
    _engine = None
    _engine_model = None

    def __init__(self, spacy_model: str, keep_terms: list[str] | None = None,
                 always_redact: list[str] | None = None) -> None:
        self.spacy_model = spacy_model
        self._lock = threading.Lock()
        self._keep: set[str] = set()
        self._keep_phrases: list[str] = []
        for term in keep_terms or []:
            self.keep(term)
        self.always_redact = [t for t in (always_redact or []) if t.strip()]
        self.forward: dict[tuple[str, str], str] = {}
        self.backward: dict[str, str] = {}
        self.counters: dict[str, int] = {}
        self.log: list[dict] = []
        self.name_parts: dict[str, str] = {}   # "neha" -> "<PERSON_1>" once "Neha Kapoor" was redacted

    # ------------------------------------------------------------ engine
    @classmethod
    def engine(cls, spacy_model: str):
        with cls._engine_lock:
            if cls._engine is None or cls._engine_model != spacy_model:
                from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
                from presidio_analyzer.nlp_engine import NlpEngineProvider

                provider = NlpEngineProvider(nlp_configuration={
                    "nlp_engine_name": "spacy",
                    "models": [{"lang_code": "en", "model_name": spacy_model}],
                })
                registry = RecognizerRegistry()
                registry.load_predefined_recognizers()
                from presidio_analyzer.predefined_recognizers import (
                    InAadhaarRecognizer, InPanRecognizer, InPassportRecognizer,
                    InVehicleRegistrationRecognizer, InVoterRecognizer,
                )
                for rec in (InAadhaarRecognizer(), InPanRecognizer(), InPassportRecognizer(),
                            InVehicleRegistrationRecognizer(), InVoterRecognizer()):
                    registry.add_recognizer(rec)
                try:
                    from presidio_analyzer.predefined_recognizers import InGstinRecognizer
                    registry.add_recognizer(InGstinRecognizer())
                except ImportError:
                    pass
                for rec in _custom_recognizers():
                    registry.add_recognizer(rec)
                cls._engine = AnalyzerEngine(
                    registry=registry, nlp_engine=provider.create_engine(), supported_languages=["en"]
                )
                cls._engine_model = spacy_model
            return cls._engine

    def warm_up(self) -> None:
        self.engine(self.spacy_model).analyze(text="Warm up for Neha.", language="en")

    # ------------------------------------------------------------ allowlist
    def keep(self, name: str) -> None:
        """Never redact this name or term (and, for multi-word names, each word in it)."""
        name = (name or "").strip()
        if not name:
            return
        with self._lock:
            self._keep_phrases.append(name.lower())
            self._keep.add(name.lower())
            for part in re.split(r"[\s_.\-]+", name):
                if len(part) >= 3:
                    self._keep.add(part.lower())

    def _is_kept(self, text: str) -> bool:
        low = text.lower().strip(" .,'\"")
        low = re.sub(r"'s$", "", low)
        if low in self._keep:
            return True
        words = [w for w in re.split(r"[\s_.\-]+", low) if w]
        return bool(words) and all(w in self._keep for w in words)

    # ------------------------------------------------------------ core
    def _placeholder(self, entity: str, original: str) -> str:
        kind = PLACEHOLDER_NAMES.get(entity, entity)
        key = (kind, original.strip().lower())
        with self._lock:
            if key not in self.forward:
                self.counters[kind] = self.counters.get(kind, 0) + 1
                ph = f"<{kind}_{self.counters[kind]}>"
                self.forward[key] = ph
                self.backward[ph] = original.strip()
            return self.forward[key]

    def find(self, text: str) -> list[Finding]:
        findings: list[Finding] = []
        results = self.engine(self.spacy_model).analyze(text=text, language="en", entities=ENTITIES)
        for r in results:
            span = text[r.start:r.end]
            if r.entity_type == "PERSON" and self._is_kept(span):
                continue
            if r.score < 0.3 and r.entity_type != "PERSON":
                continue
            findings.append(Finding(r.start, r.end, r.entity_type, span))
        for term in self.always_redact:
            for m in re.finditer(re.escape(term), text, re.IGNORECASE):
                findings.append(Finding(m.start(), m.end(), "ALWAYS_REDACT", m.group(0)))
        # Drop overlaps: keep the longest span starting first.
        # On a tie, a specific ID beats a phone number, and both beat a guessed name.
        rank = {"PERSON": 2, "PHONE_NUMBER": 1, "IN_PHONE": 1}
        findings.sort(key=lambda f: (f.start, -(f.end - f.start), rank.get(f.entity, 0)))
        merged: list[Finding] = []
        for f in findings:
            if merged and f.start < merged[-1].end:
                continue
            merged.append(f)
        return merged

    def redact(self, text: str) -> str:
        """Returns the text with personal identifiers replaced by placeholders."""
        text = normalize_spoken_numbers(text)
        # Shield existing placeholders and kept phrases from the analyzer.
        out = []
        last = 0
        for f in self.find(text):
            if PLACEHOLDER_RE.fullmatch(f.text.strip()):
                continue
            out.append(text[last:f.start])
            ph = (self._known_person(f.text) if f.entity == "PERSON" else None) or self._placeholder(f.entity, f.text)
            out.append(ph)
            self.log.append({"entity": f.entity, "placeholder": ph})
            if f.entity == "PERSON":
                self._remember_name(f.text, ph)
            last = f.end
        out.append(text[last:])
        return self._redact_known_names("".join(out))

    def _known_person(self, name: str) -> str | None:
        """A bare 'Neha' after 'Neha Kapoor' was redacted gets Neha Kapoor's placeholder."""
        parts = [re.sub(r"'s$", "", p).lower() for p in re.split(r"[\s.\-]+", name.strip()) if p]
        found = {self.name_parts[p] for p in parts if p in self.name_parts}
        return found.pop() if len(found) == 1 else None

    def _remember_name(self, name: str, placeholder: str) -> None:
        """'Neha Kapoor' -> later a bare 'Neha' or 'Mehta' gets the same placeholder."""
        with self._lock:
            for part in re.split(r"[\s.\-]+", name.strip()):
                part = re.sub(r"'s$", "", part).lower()
                if len(part) >= 3 and part not in self._keep:
                    self.name_parts.setdefault(part, placeholder)

    def _redact_known_names(self, text: str) -> str:
        if not self.name_parts:
            return text
        pattern = re.compile(r"(?<![<\w])(" + "|".join(re.escape(p) for p in self.name_parts) + r")('s)?\b",
                             re.IGNORECASE)
        text = pattern.sub(lambda m: self.name_parts[m.group(1).lower()] + (m.group(2) or ""), text)
        # 'Neha Kapoor' replaced part by part reads '<PERSON_1> <PERSON_1>': keep one.
        return re.sub(r"(<PERSON_\d+>)(?:\s+\1)+", r"\1", text)

    def final_check(self, text: str) -> str:
        """Last pass on anything about to leave the PC: numbers and emails only, cheap and strict."""
        def sub(pattern: str, entity: str, s: str) -> str:
            return re.sub(pattern, lambda m: self._placeholder(entity, m.group(0)), s)

        text = sub(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+", "EMAIL_ADDRESS", text)
        def phone(m: re.Match[str]) -> str:
            digits = re.sub(r"\D", "", m.group(0))
            return self._placeholder("PHONE_NUMBER", m.group(0)) if len(digits) >= 10 else m.group(0)

        text = re.sub(r"(?<![\w<:])\+?\d[\d \-]{8,}\d(?![\w>:])", phone, text)
        return text

    def restore(self, text: str) -> str:
        """Puts the real words back into text coming from Claude Code (local use only)."""
        return PLACEHOLDER_RE.sub(lambda m: self.backward.get(m.group(0), m.group(0)), text)

    def mapping(self) -> dict[str, str]:
        return dict(self.backward)
