
from functools import lru_cache

from argostranslate import translate

from libretranslate.detect import Detector

__languages = None
aliases = {
    'pb': 'pt-BR',
    'zh': 'zh-Hans',
    'zt': 'zh-Hant',
}
rev_aliases = {v.lower(): k for k, v in aliases.items()}

def iso2model(lang):
    if isinstance(lang, list):
        return [iso2model(l) for l in lang]
    
    if not isinstance(lang, str):
        return lang

    lang = lang.lower()
    return rev_aliases.get(lang, lang)

def model2iso(lang):
    if isinstance(lang, dict) and 'language' in lang:
        d = dict(lang)
        d['language'] = model2iso(d['language'])
        return d
    elif isinstance(lang, list):
        return [model2iso(l) for l in lang]
    
    lang = lang.lower()
    return aliases.get(lang, lang)

def load_languages():
    global __languages

    if __languages is None or len(__languages) == 0:
        __languages = translate.get_installed_languages()

    return __languages

@lru_cache(maxsize=None)
def load_lang_codes():
    languages = load_languages()
    return tuple(l.code for l in languages)

def get_language_with_fallback(lang_code, languages):
    lang = next((l for l in languages if l.code == lang_code), None)
    if lang is not None:
        return lang
    
    language_variants = {
        'pt': ['pb'],
        'pb': ['pt'],
        'zh': ['zt'],
        'zt': ['zh']
    }
    
    fallbacks = language_variants.get(lang_code, [])
    for fallback_code in fallbacks:
        fallback_lang = next((l for l in languages if l.code == fallback_code), None)
        if fallback_lang is not None:
            return fallback_lang
    
    return None

def detect_languages(text):
    # detect batch processing
    if isinstance(text, list):
        is_batch = True
    else:
        is_batch = False
        text = [text]

    lang_codes = load_lang_codes()

    # get the candidates
    candidates = []
    for t in text:
        try:
            d = Detector(lang_codes).detect(t)
            for i in range(len(d)):
                d[i].text_length = len(t)
            candidates.extend(d)
        except Exception as e:
            print(str(e))

    # total read bytes of the provided text
    text_length_total = sum(c.text_length for c in candidates)

    # this happens if no language could be detected
    if not candidates:
        # use language "en" by default but with zero confidence
        return [{"confidence": 0.0, "language": "en"}]

    # for multiple occurrences of the same language (can happen on batch detection)
    # calculate the average confidence for each language
    if is_batch:
        temp_average_list = []
        for lang_code in lang_codes:
            # get all candidates for a specific language
            lc = list(filter(lambda l: l.code == lang_code, candidates))
            if len(lc) > 1:
                # if more than one is present, calculate the average confidence
                lang = lc[0]
                lang.confidence = sum(l.confidence for l in lc) / len(lc)
                lang.text_length = sum(l.text_length for l in lc)
                temp_average_list.append(lang)
            elif lc:
                # otherwise just add it to the temporary list
                temp_average_list.append(lc[0])

        if temp_average_list:
            # replace the list
            candidates = temp_average_list

    # sort the candidates descending based on the detected confidence
    candidates.sort(
        key=lambda l: 0 if text_length_total == 0 else (l.confidence * l.text_length) / text_length_total, reverse=True
    )

    return [{"confidence": l.confidence, "language": l.code} for l in candidates]


def detect_batch_languages(texts, min_length=20, min_confidence=90):
    """Detect the language of each text of a batch.

    Short or ambiguous texts use the language of the batch as a whole,
    since detection is unreliable on them.
    """
    overall = detect_languages(texts)[0]
    results = []
    for text in texts:
        detected = overall
        if len(text.strip()) >= min_length:
            own = detect_languages(text)[0]
            if own["confidence"] >= min_confidence:
                detected = own
        results.append(detected)
    return results


# Sentence-ending marks that are equivalent across scripts
END_MARKS = {
    '.': '.', '。': '.', '．': '.', '।': '.', '۔': '.', '።': '.', '။': '.', '։': '.',
    '?': '?', '？': '?', '؟': '?',
    '!': '!', '！': '!',
    ',': ',', '，': ',', '、': ',', '،': ',',
    ';': ';', '；': ';', '؛': ';',
}

def split_end_mark(text):
    """Split text into (body, mark, kind); mark and kind are empty if there's no end mark"""
    body = text.rstrip('.。…')
    mark = text[len(body):]
    if len(mark) > 1 or mark == '…':
        return body, mark, 'ellipsis'

    if text and text[-1] in END_MARKS:
        return text[:-1], text[-1], END_MARKS[text[-1]]

    return text, '', ''

def same_end_mark(a, b):
    # Greek uses ; as question mark
    return a == b or {a, b} == {'?', ';'}

def improve_translation_formatting(source, translation, improve_punctuation=True, remove_single_word_duplicates=True, target_lang=None):
    source = source.strip()

    if not len(source):
        return ""

    if not translation.strip():
        return source

    if improve_punctuation:
        _, source_mark, source_kind = split_end_mark(source)
        body, _, translation_kind = split_end_mark(translation)

        if not same_end_mark(source_kind, translation_kind):
            if not body.strip():
                return source
            translation = body + source_mark

    # A workaround for certain language models that output
    # the single word repeated ad-infinitum (the "salad" bug)
    # https://github.com/LibreTranslate/LibreTranslate/issues/46
    if remove_single_word_duplicates:
        if len(source) < 20 and source.count(" ") == 0 and translation.count(" ") > 0:
            bow = translation.split()
            count = {}
            for word in bow:
                count[word] = count.get(word, 0) + 1

            for word in count:
                if count[word] / len(count) >= 2:
                    translation = bow[0]
                    break

    # German capitalizes nouns, so the model's casing must be kept
    keep_case = target_lang == 'de'

    if source.islower() and not keep_case:
        return translation.lower()

    # A single uppercase letter ("I", "A") is a capitalized word, not an all caps text
    if source.isupper() and sum(c.isalpha() for c in source) > 1:
        return translation.upper()

    if len(translation) == 0:
        return source

    if source[0].islower() and not keep_case:
        return translation[0].lower() + translation[1:]

    if source[0].isupper():
        return translation[0].upper() + translation[1:]

    return translation

