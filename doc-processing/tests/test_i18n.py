"""Arayüz dili: Türkçe / İngilizce seçimi, çeviri sözlüğünün eksiksizliği, güvenli yönlendirme."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from docproc import i18n
from docproc.app import create_app
from docproc.integrations import ServiceUnavailable
from docproc.settings import Settings
from shared.llm import get_llm

TEMPLATES = Path(__file__).resolve().parents[1] / "docproc" / "templates"
TOKEN = "gizli"


class _NoMail:
    """E-posta servisi yokmuş gibi davranan istemci (panel hata kartı gösterir)."""

    def health(self):
        raise ServiceUnavailable("yok")

    def stats(self):
        raise ServiceUnavailable("yok")

    def emails(self, **_):
        raise ServiceUnavailable("yok")


def _client(tmp_path, default_lang="tr"):
    s = Settings(f"sqlite:///{tmp_path / 'p.db'}", tmp_path / "up", TOKEN, default_lang=default_lang)
    c = TestClient(create_app(s, llm=get_llm("mock"), email_client=_NoMail()))
    c.post("/login", data={"token": TOKEN})
    return c


def _template_keys() -> set[str]:
    keys = set()
    for f in TEMPLATES.glob("*.html"):
        for m in re.finditer(r"""\bt\('((?:[^'\\]|\\.)*)'""", f.read_text(encoding="utf-8")):
            keys.add(m.group(1).replace("\\'", "'"))
    return keys


def test_every_template_key_has_an_english_translation():
    missing = sorted(k for k in _template_keys() if k not in i18n.EN)
    assert not missing, f"İngilizce karşılığı eksik: {missing[:10]}"


def test_placeholders_match_between_languages():
    for tr_text, en_text in i18n.EN.items():
        assert sorted(re.findall(r"\{\d+\}", tr_text)) == sorted(re.findall(r"\{\d+\}", en_text)), tr_text


def test_translate_exact_and_pattern_and_unknown_text():
    assert i18n.translate("Belgeler", "en") == "Documents"
    assert i18n.translate("Belgeler", "tr") == "Belgeler"
    assert (
        i18n.translate("3 belge işlendi: 1 otomatik onaylı, 2 inceleme bekliyor.", "en")
        == "3 documents processed: 1 auto-approved, 2 awaiting review."
    )
    assert i18n.translate("Kalem toplamı (10.00) ara toplamla (12.00) uyuşmuyor.", "en") == (
        "The sum of the lines (10.00) does not match the subtotal (12.00)."
    )
    assert i18n.translate("Ege Zeytin Ürünleri San. Ltd. Şti.", "en") == "Ege Zeytin Ürünleri San. Ltd. Şti."


def test_language_choice_order_cookie_header_default(tmp_path):
    c = _client(tmp_path)
    assert "Genel bakış" in c.get("/").text  # başlık yok, çerez yok: varsayılan Türkçe
    assert "Overview" in c.get("/", headers={"accept-language": "en-US,en;q=0.9"}).text
    assert "Genel bakış" in c.get("/", headers={"accept-language": "tr-TR,tr;q=0.9"}).text
    c.cookies.set("dil", "en")  # çerez, tarayıcı dilinden önce gelir
    assert "Overview" in c.get("/", headers={"accept-language": "tr-TR"}).text
    assert _client(tmp_path, "en").get("/").text.count("Overview") >= 1  # DEFAULT_LANG=en


def test_switch_endpoint_sets_cookie_and_only_redirects_to_local_paths(tmp_path):
    c = _client(tmp_path)
    r = c.get("/dil/en?next=/belgeler?status=failed", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/belgeler?status=failed"
    assert "dil=en" in r.headers["set-cookie"]
    for evil in ("https://evil.example/", "//evil.example", "/\\evil.example"):
        loc = c.get("/dil/tr", params={"next": evil}, follow_redirects=False).headers["location"]
        assert loc == "/", evil
    assert "dil=" not in c.get("/dil/xx", follow_redirects=False).headers.get("set-cookie", "")


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/belgeler",
        "/ara?q=test",
        "/sistem",
        "/dogruluk",
        "/geri-bildirim",
        "/firmalar",
        "/ogrenilen",
        "/entegrasyonlar",
        "/uslup",
    ],
)
def test_english_pages_have_no_leftover_turkish_ui_text(tmp_path, path):
    c = _client(tmp_path)
    c.cookies.set("dil", "en")
    html = c.get(path).text
    text = re.sub(r"<(script|style).*?</\1>", "", html, flags=re.S)
    text = re.sub(r"<[^>]+>", "\n", text)
    leftovers = [
        line.strip()
        for line in text.splitlines()
        if re.search(r"[çğıöşüÇĞİÖŞÜ]", line) and "Marmara" not in line  # firma adı yapılandırmadır
    ]
    assert not leftovers, leftovers[:5]


def test_language_links_are_on_the_login_page_and_keep_the_page(tmp_path):
    c = _client(tmp_path)
    anon = TestClient(c.app)
    html = anon.get("/login").text
    assert "/dil/tr?next=/login" in html and "/dil/en?next=/login" in html
    assert 'lang="tr"' in html and 'lang="en"' in anon.get("/login", headers={"accept-language": "en"}).text
