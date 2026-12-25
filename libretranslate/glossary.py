import json
import re

from argostranslate.translate import Hypothesis, ITranslation

from libretranslate.language import improve_translation_formatting, iso2model

MAX_TERMS = 500
MAX_TERM_LENGTH = 200

# Models copy these to the output reliably across languages
PLACEHOLDER_PREFIXES = ("ZQ", "XQ", "QZ", "QX")

# Word characters, except for scripts that don't separate words with spaces
WORD_CHAR = r"[^\W\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]"
SENTENCE_START = re.compile(r"(?:^|[.!?。！？]\s+|\n\s*)[\"'“‘«(¿¡]*$")


def parse_terms(terms):
    """Validate a {term: translation} dict (or its JSON representation).

    A null translation means that the term must be kept as is.
    Raises ValueError if it's not valid.
    """
    if isinstance(terms, str):
        terms = json.loads(terms) if terms.strip() else {}
    if terms is None:
        return {}
    if not isinstance(terms, dict):
        raise ValueError("glossary must be an object")
    if len(terms) > MAX_TERMS:
        raise ValueError(f"glossary cannot have more than {MAX_TERMS} terms")

    result = {}
    for term, translation in terms.items():
        for value in (term, translation):
            if value is None:
                continue
            if not isinstance(value, str) or not value.strip() or "\n" in value:
                raise ValueError("glossary terms must be non-empty, single line strings")
            if len(value) > MAX_TERM_LENGTH:
                raise ValueError(f"glossary terms cannot exceed {MAX_TERM_LENGTH} characters")
        result[term.strip()] = None if translation is None else translation.strip()
    return result


class Glossary:
    """Server-wide glossary: a list of {source, target, terms} entries"""

    def __init__(self, entries=()):
        if not isinstance(entries, (list, tuple)):
            raise ValueError("glossary file must contain a list")
        self.entries = []
        for entry in entries:
            if not isinstance(entry, dict) or "terms" not in entry:
                raise ValueError("glossary entries must be objects with a \"terms\" key")
            self.entries.append((
                iso2model(entry.get("source", "*")),
                iso2model(entry.get("target", "*")),
                parse_terms(entry["terms"]),
            ))
        # Specific languages override wildcards
        self.entries.sort(key=lambda e: (e[0] != "*") + (e[1] != "*"))

    @classmethod
    def from_file(cls, path):
        with open(path, encoding="utf-8") as f:
            return cls(json.load(f))

    def terms_for(self, source_lang, target_lang):
        terms = {}
        for source, target, entry_terms in self.entries:
            if source in ("*", source_lang) and target in ("*", target_lang):
                terms.update(entry_terms)
        return terms


def compile_terms(terms):
    # Lowercase terms match any casing, the others ("US", "Apple") only their own
    patterns = []
    for term in sorted(terms, key=lambda t: (-len(t), t.islower())):
        pattern = re.escape(term)
        if re.match(WORD_CHAR, term[0]):
            pattern = f"(?<!{WORD_CHAR})" + pattern
        if re.match(WORD_CHAR, term[-1]):
            pattern += f"(?!{WORD_CHAR})"
        patterns.append(f"(?i:{pattern})" if term == term.lower() else pattern)
    return re.compile("|".join(patterns))


class GlossaryTranslation(ITranslation):
    """Wraps a translation, enforcing how some terms are translated.

    Terms are replaced with placeholders, which are swapped with their
    translation after the text has been translated.
    """

    def __init__(self, underlying, terms):
        self.underlying = underlying
        self.from_lang = underlying.from_lang
        self.to_lang = underlying.to_lang
        self.terms = terms
        self.pattern = compile_terms(terms)

    def format(self, source, translation):
        return improve_translation_formatting(source, translation, target_lang=self.to_lang.code)

    def hypotheses(self, input_text, num_hypotheses=4, formatted=False):
        """If formatted is True, the formatting of the source is also applied.

        It can't be applied to the result, since it would alter the terms.
        """
        found = []
        prefix = next((p for p in PLACEHOLDER_PREFIXES if not re.search(p + r"\d", input_text, re.I)), None)

        def mask(match):
            found.append(match)
            return f"{prefix}{len(found) - 1}"

        masked = self.pattern.sub(mask, input_text) if prefix else input_text

        if not found:
            hypotheses = self.underlying.hypotheses(input_text, num_hypotheses)
            if formatted:
                hypotheses = [Hypothesis(self.format(input_text, h.value), h.score) for h in hypotheses]
            return hypotheses

        placeholder = re.compile(prefix + r"(\d+)", re.I)
        hypotheses = self.translate_masked(masked, placeholder, num_hypotheses)
        if not hypotheses:
            # Translate line by line, to limit what's affected by missing placeholders
            lines = [self.translate_line(line, placeholder) for line in masked.split("\n")]
            hypotheses = [Hypothesis("\n".join(lines), 0)]

        return [
            Hypothesis(
                self.restore(self.format(masked, h.value) if formatted else h.value, placeholder, found, input_text),
                h.score,
            ) for h in hypotheses
        ]

    def translate_masked(self, masked, placeholder, num_hypotheses):
        """Returns only the hypotheses that have all of the placeholders"""
        if not re.search(r"\w", placeholder.sub("", masked)):
            return [Hypothesis(masked, 0)]

        expected = sorted(placeholder.findall(masked))
        return [
            h for h in self.underlying.hypotheses(masked, num_hypotheses)
            if sorted(placeholder.findall(h.value)) == expected
        ]

    def translate_line(self, line, placeholder):
        if not line.strip():
            return line

        hypotheses = self.translate_masked(line, placeholder, 4)
        if hypotheses:
            return hypotheses[0].value

        # Last resort: translate the text around the terms
        result = ""
        end = 0
        for match in placeholder.finditer(line):
            result += self.translate_part(line[end:match.start()]) + match.group()
            end = match.end()
        return result + self.translate_part(line[end:])

    def translate_part(self, part):
        text = part.strip()
        if not re.search(r"\w", text):
            return part
        start = part.index(text)
        translated = self.format(text, self.underlying.translate(text))
        return part[:start] + translated + part[start + len(text):]

    def restore(self, translated, placeholder, found, source):
        def unmask(match):
            original = found[int(match.group(1))]
            text = original.group()
            if text in self.terms:
                translation = self.terms[text]
            else:
                translation = self.terms[text.lower()]
            if translation is None:
                return text
            if text.lower() not in self.terms or translation != translation.lower():
                return translation # The casing is explicit

            if len(text) > 1 and text.isupper():
                return translation.upper()

            if is_sentence_start(translated, match.start()):
                first = next((c for c in source if c.isalpha()), "")
                capitalize = match.start() > 0 or not first.islower()
            else:
                capitalize = text[0].isupper() and not is_sentence_start(source, original.start())
            return translation[0].upper() + translation[1:] if capitalize else translation

        return placeholder.sub(unmask, translated)


def is_sentence_start(text, position):
    line_start = max(text.rfind("\n", 0, position), 0)
    return SENTENCE_START.search(text[line_start:position]) is not None
