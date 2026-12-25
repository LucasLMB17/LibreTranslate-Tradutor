import pytest

from libretranslate import cache, flood, language, storage
from libretranslate.language import detect_batch_languages, improve_translation_formatting


@pytest.mark.parametrize("source,translation,expected", [
    ("I", "Eu", "Eu"),
    ("HELLO", "Olá", "OLÁ"),
    ("hello", "Olá", "olá"),
    ("Hello.", "你好。", "你好。"),
    ("Really?", "真的吗？", "真的吗？"),
    ("Really?", "Αλήθεια;", "Αλήθεια;"),
    ("Hello!", "Olá.", "Olá!"),
    ("Hello.", "Olá", "Olá."),
    ("Hello", "Olá.", "Olá"),
    ("Hello", "Olá...", "Olá"),
    ("Wait…", "Espere...", "Espere..."),
    ("Wait...", "Espere.", "Espere..."),
    ("Hi!", ".", "Hi!"),
    ("Hi", "  ", "Hi"),
    ("...", "...", "..."),
])
def test_formatting(source, translation, expected):
    assert improve_translation_formatting(source, translation) == expected


def test_formatting_keeps_german_nouns():
    assert improve_translation_formatting("house", "Haus", target_lang="de") == "Haus"


def test_batch_detects_each_text(monkeypatch):
    monkeypatch.setattr(language, "load_lang_codes", lambda: ("en", "es", "pt"))
    texts = [
        "The weather is really beautiful today, let's go for a walk.",
        "¿Dónde está la biblioteca? Necesito devolver estos libros hoy.",
    ]
    assert [d["language"] for d in detect_batch_languages(texts)] == ["en", "es"]


def test_batch_short_text_uses_batch_language(monkeypatch):
    monkeypatch.setattr(language, "load_lang_codes", lambda: ("en", "es", "pt"))
    texts = ["Necesito devolver estos libros a la biblioteca hoy por la tarde.", "no"]
    assert [d["language"] for d in detect_batch_languages(texts)] == ["es", "es"]


def test_cache_keys_and_roundtrip():
    storage.setup("memory://")
    c = cache.TranslationCache(["all"])
    keys = {c.hit(q, "en", "pt", "text", 0)[0] for q in ("a", ["a"], ["a", "b"], ["a|b"])}
    assert len(keys) == 4

    for content, expected in (({"a": 1}, '{"a": 1}'), ("text", "text")):
        key, _ = c.hit("q", "en", "pt", "text", 0)
        c.cache(key, content)
        assert c.hit("q", "en", "pt", "text", 0)[1] == expected


def test_forgive_banned_memory_storage(monkeypatch):
    storage.setup("memory://")
    monkeypatch.setattr(flood, "active", True)
    monkeypatch.setattr(flood, "threshold", 2)
    flood.report("192.0.2.1")
    assert not flood.is_banned("192.0.2.1")
    flood.report("192.0.2.1")
    assert flood.is_banned("192.0.2.1")
    flood.forgive_banned()
    assert not flood.is_banned("192.0.2.1")
