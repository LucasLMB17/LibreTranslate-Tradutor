import io
import json
import sys

import pytest
from argostranslate.translate import Hypothesis, ITranslation

from libretranslate.app import create_app
from libretranslate.glossary import Glossary, GlossaryTranslation, parse_terms
from libretranslate.main import get_args


class FakeLang:
    code = "pt"


class FakeTranslation(ITranslation):
    from_lang = to_lang = FakeLang()

    def __init__(self, fn):
        self.fn = fn

    def hypotheses(self, input_text, num_hypotheses=4):
        return [Hypothesis(self.fn(input_text), 0)] * num_hypotheses


def run(text, terms, fn=lambda t: t):
    return GlossaryTranslation(FakeTranslation(fn), terms).hypotheses(text, 1, formatted=True)[0].value


@pytest.mark.parametrize("text,terms,expected", [
    ("open the dashboard now", {"dashboard": "painel"}, "open the painel now"),
    ("Dashboard is down. Dashboard!", {"dashboard": "painel"}, "Painel is down. Painel!"),
    ("THE DASHBOARD", {"dashboard": "painel"}, "THE PAINEL"),
    ("dashboard", {"dashboard": "painel"}, "painel"),
    ("dashboards", {"dashboard": "painel"}, "dashboards"),
    ("call us in the US", {"US": "EUA"}, "call us in the EUA"),
    ("My iphone", {"iphone": "iPhone"}, "My iPhone"),
    ("Iphone rocks", {"iphone": "iPhone"}, "iPhone rocks"),
    ("Use LibreTranslate", {"LibreTranslate": None}, "Use LibreTranslate"),
    ("使用LibreTranslate吧", {"LibreTranslate": "LT"}, "使用LT吧"),
    ("the pull request list", {"pull": "x", "pull request": "PR"}, "the PR list"),
    ("C++ and c", {"C++": "Cpp"}, "Cpp and c"),
    ("keep ZQ0 and foo", {"foo": "bar"}, "keep ZQ0 and bar"),
    (" ".join(["foo"] * 12), {"foo": "bar"}, " ".join(["bar"] * 12)),
])
def test_terms(text, terms, expected):
    assert run(text, terms) == expected


def test_lost_placeholders():
    # A model that drops all placeholders
    def drop(text):
        return " ".join(w for w in text.split(" ") if not w.startswith("ZQ"))

    assert run("one foo two\n\nthree foo.", {"foo": "bar"}, drop) == "one bar two\n\nthree bar."


def test_server_glossary_precedence():
    g = Glossary([
        {"source": "en", "target": "pt-BR", "terms": {"a": "specific"}},
        {"terms": {"a": "generic", "b": None}},
    ])
    assert g.terms_for("en", "pb") == {"a": "specific", "b": None}
    assert g.terms_for("en", "es") == {"a": "generic", "b": None}


@pytest.mark.parametrize("value", ["[1]", "{bad", {"a": 1}, {"": "a"}, {"a": ""}, {"a": "x" * 201},
                                   {str(i): "a" for i in range(501)}])
def test_invalid_terms(value):
    with pytest.raises(ValueError):
        parse_terms(value)


@pytest.fixture()
def glossary_client(tmp_path):
    path = tmp_path / "glossary.json"
    path.write_text(json.dumps([{"source": "en", "target": "es", "terms": {"dashboard": "tablero"}}]))
    sys.argv = ["", "--load-only", "en,es", "--glossary", str(path), "--translation-cache", "all"]
    return create_app(get_args()).test_client()


def test_api(glossary_client):
    def translate(**kwargs):
        res = glossary_client.post("/translate", json={
            "q": "Open the dashboard.", "source": "en", "target": "es", **kwargs})
        assert res.status_code == 200
        return res.json["translatedText"]

    assert "tablero" in translate()
    # The request has precedence, and the cache must not mix them up
    assert "cuadro de mando" in translate(glossary={"dashboard": "cuadro de mando"})
    assert "tablero" in translate()
    assert "tablero" in translate(q=["Open the dashboard."])[0]
    assert "<b>tablero</b>" in translate(q="<p>Open the <b>dashboard</b> now.</p>", format="html")


def test_api_form_and_file(glossary_client):
    data = {"source": "en", "target": "es", "glossary": '{"dashboard": "consola"}'}
    res = glossary_client.post("/translate", data={"q": "Open the dashboard.", **data})
    assert "consola" in res.json["translatedText"]

    res = glossary_client.post("/translate_file", data={
        "file": (io.BytesIO(b"Open the dashboard."), "test.txt"), **data})
    assert res.status_code == 200
    name = res.json["translatedFileUrl"].rsplit("/", 1)[1]
    assert "consola" in glossary_client.get(f"/download_file/{name}").get_data(as_text=True)


def test_api_invalid_glossary(glossary_client):
    res = glossary_client.post("/translate", json={"q": "Hello", "source": "en", "target": "es", "glossary": [1]})
    assert res.status_code == 400
    assert "glossary" in res.json["error"]
