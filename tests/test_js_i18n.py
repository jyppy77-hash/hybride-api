"""
Tests P3 — JS i18n labels (config/js_i18n.py).
Covers:
  - Label dict structure (both langs have same keys)
  - get_js_labels returns correct lang
  - Fallback to FR on unknown lang
  - Placeholder patterns ({n}, {s}) consistent across langs
  - Injection in rendered HTML (window.LotoIA_i18n, window.LotoIA_lang)
  - Unified JS paths in render_template defaults
  - EN routes no longer reference EN-specific JS files
"""

import json
import os
from unittest.mock import patch, MagicMock

import pytest


# ── Patches ─────────────────────────────────────────────────────────
_static_patch = patch("fastapi.staticfiles.StaticFiles.__init__", return_value=None)
_static_call = patch("fastapi.staticfiles.StaticFiles.__call__", return_value=None)
_db_module_patch = patch.dict(os.environ, {
    "DB_PASSWORD": "fake", "DB_USER": "test", "DB_NAME": "testdb",
})


def _make_request():
    r = MagicMock()
    r.url.path = "/euromillions"
    r.query_params = {}
    r.cookies = {}
    r.headers = {}
    return r


# ═══════════════════════════════════════════════
# 1-3: Label dict structure
# ═══════════════════════════════════════════════

def test_labels_has_all_6_langs():
    """_LABELS dict has all 6 language keys."""
    from config.js_i18n import _LABELS
    for lang in ("fr", "en", "es", "pt", "de", "nl"):
        assert lang in _LABELS, f"Missing {lang} in _LABELS"


def test_labels_same_keys():
    """FR, EN, ES, PT and DE have exactly the same set of keys."""
    from config.js_i18n import _LABELS
    fr_keys = set(_LABELS["fr"].keys())
    for lang in ("en", "es", "pt", "de", "nl"):
        lang_keys = set(_LABELS[lang].keys())
        missing_in_lang = fr_keys - lang_keys
        missing_in_fr = lang_keys - fr_keys
        assert not missing_in_lang, f"Missing in {lang.upper()}: {missing_in_lang}"
        assert not missing_in_fr, f"Missing in FR (extra in {lang.upper()}): {missing_in_fr}"


def test_labels_all_strings():
    """All label values are non-empty strings."""
    from config.js_i18n import _LABELS
    for lang in ("fr", "en", "es", "pt", "de", "nl"):
        for key, val in _LABELS[lang].items():
            assert isinstance(val, str), f"{lang}.{key} is {type(val)}"
            assert len(val) > 0, f"{lang}.{key} is empty"


# ═══════════════════════════════════════════════
# 4-5: get_js_labels
# ═══════════════════════════════════════════════

def test_get_js_labels_fr():
    """get_js_labels('fr') returns FR labels."""
    from config.js_i18n import get_js_labels
    labels = get_js_labels("fr")
    assert labels["locale"] == "fr-FR"
    assert "Erreur" in labels["api_error"]


def test_get_js_labels_en():
    """get_js_labels('en') returns EN labels."""
    from config.js_i18n import get_js_labels
    labels = get_js_labels("en")
    assert labels["locale"] == "en-GB"
    assert "Error" in labels["api_error"]


def test_get_js_labels_de():
    """get_js_labels('de') returns DE labels."""
    from config.js_i18n import get_js_labels
    labels = get_js_labels("de")
    assert labels["locale"] == "de-DE"
    assert "Fehler" in labels["api_error"]


def test_get_js_labels_nl():
    """get_js_labels('nl') returns NL labels."""
    from config.js_i18n import get_js_labels
    labels = get_js_labels("nl")
    assert labels["locale"] == "nl-BE"
    assert "fout" in labels["api_error"].lower()


def test_get_js_labels_fallback():
    """Unknown lang falls back to FR."""
    from config.js_i18n import get_js_labels
    labels = get_js_labels("xx")
    assert labels["locale"] == "fr-FR"


# ═══════════════════════════════════════════════
# 6-7: Placeholder consistency
# ═══════════════════════════════════════════════

def test_placeholder_consistency():
    """Keys with {n} or {s} in FR also have them in EN, ES, PT and DE."""
    from config.js_i18n import _LABELS
    for key in _LABELS["fr"]:
        fr_val = _LABELS["fr"][key]
        for lang in ("en", "es", "pt", "de", "nl"):
            lang_val = _LABELS[lang][key]
            if "{n}" in fr_val:
                assert "{n}" in lang_val, f"{key}: FR has {{n}} but {lang.upper()} does not"
            if "{s}" in fr_val:
                assert "{s}" in lang_val, f"{key}: FR has {{s}} but {lang.upper()} does not"


def test_locale_values():
    """Locale keys are valid BCP-47 tags."""
    from config.js_i18n import _LABELS
    assert _LABELS["fr"]["locale"] == "fr-FR"
    assert _LABELS["en"]["locale"] == "en-GB"
    assert _LABELS["es"]["locale"] == "es-ES"
    assert _LABELS["pt"]["locale"] == "pt-PT"
    assert _LABELS["de"]["locale"] == "de-DE"
    assert _LABELS["nl"]["locale"] == "nl-BE"


# ═══════════════════════════════════════════════
# 8-9: Key count sanity
# ═══════════════════════════════════════════════

def test_minimum_key_count():
    """At least 100 i18n keys per language."""
    from config.js_i18n import _LABELS
    for lang in ("fr", "en", "es", "pt", "de", "nl"):
        assert len(_LABELS[lang]) >= 100, f"{lang} has only {len(_LABELS[lang])} keys"


def test_key_naming_convention():
    """All keys are lowercase with underscores (snake_case) or digits."""
    import re
    from config.js_i18n import _LABELS
    pattern = re.compile(r'^[a-z][a-z0-9_]*$')
    for key in _LABELS["fr"]:
        assert pattern.match(key), f"Key '{key}' does not match snake_case"


# ═══════════════════════════════════════════════
# 10-11: Injection in rendered HTML
# ═══════════════════════════════════════════════

def test_js_labels_injected_in_html_fr():
    """FR rendered HTML contains window.LotoIA_i18n with FR labels."""
    from config.templates import render_template
    request = _make_request()
    resp = render_template("em/historique.html", request, lang="fr", page_key="historique")
    html = resp.body.decode("utf-8")
    assert "window.LotoIA_i18n=" in html
    assert 'window.LotoIA_lang="fr"' in html
    assert "fr-FR" in html  # locale value present


def test_js_labels_injected_in_html_en():
    """EN rendered HTML contains window.LotoIA_i18n with EN labels."""
    from config.templates import render_template
    request = _make_request()
    resp = render_template("em/historique.html", request, lang="en", page_key="historique")
    html = resp.body.decode("utf-8")
    assert "window.LotoIA_i18n=" in html
    assert 'window.LotoIA_lang="en"' in html
    assert "en-GB" in html  # locale value present


def test_js_labels_valid_json():
    """The injected LotoIA_i18n is valid JSON."""
    from config.templates import render_template
    request = _make_request()
    resp = render_template("em/historique.html", request, lang="fr", page_key="historique")
    html = resp.body.decode("utf-8")
    # Extract JSON between window.LotoIA_i18n= and ;window.LotoIA_lang
    start = html.index("window.LotoIA_i18n=") + len("window.LotoIA_i18n=")
    end = html.index(";window.LotoIA_lang")
    json_str = html[start:end]
    labels = json.loads(json_str)
    assert isinstance(labels, dict)
    assert "locale" in labels


# ═══════════════════════════════════════════════
# 12-13: Unified JS paths
# ═══════════════════════════════════════════════

def test_en_html_uses_unified_js():
    """EN pages reference unified FR JS files (not EN-specific)."""
    from config.templates import render_template
    request = _make_request()
    resp = render_template(
        "em/generateur.html", request, lang="en", page_key="generateur",
        body_class="loto-page em-page", include_nav_scroll=True,
        show_disclaimer_link=True, hero_icon="⭐",
        hero_title="Grid Explorer", hero_subtitle="Stats",
    )
    html = resp.body.decode("utf-8")
    # Should NOT reference EN-specific JS
    assert "/ui/en/euromillions/static/app-em-en.js" not in html
    assert "/ui/en/euromillions/static/sponsor-popup-em-en.js" not in html
    assert "/ui/en/euromillions/static/sponsor-popup75-em-en.js" not in html
    # Should reference unified paths
    assert "app-em.js" in html
    assert "sponsor-popup75-em.js" in html


def test_en_simulator_uses_unified_js():
    """EN simulator page references unified simulateur-em.js."""
    from config.templates import render_template
    request = _make_request()
    resp = render_template(
        "em/simulateur.html", request, lang="en", page_key="simulateur",
        body_class="simulator-page em-page", include_nav_scroll=True,
        hero_icon="⭐", hero_title="Grid Analysis", hero_subtitle="Audit",
    )
    html = resp.body.decode("utf-8")
    assert "/ui/en/euromillions/static/simulateur-em-en.js" not in html
    assert "simulateur-em.js" in html


# ═══════════════════════════════════════════════
# 14-15: Specific translation spot checks
# ═══════════════════════════════════════════════

def test_gambling_urls_match_lang():
    """Gambling help URLs in JS labels match the template context."""
    from config.js_i18n import get_js_labels
    fr = get_js_labels("fr")
    en = get_js_labels("en")
    es = get_js_labels("es")
    pt = get_js_labels("pt")
    assert "joueurs-info-service.fr" in fr["gambling_url"]
    assert "gamcare.org.uk" in en["gambling_url"]
    assert "fejar.org" in es["gambling_url"]
    assert "icad.pt/ImageContent/Index/21" in pt["gambling_url"]
    de = get_js_labels("de")
    assert "check-dein-spiel.de" in de["gambling_url"]
    nl = get_js_labels("nl")
    assert "openovergokken.nl" in nl["gambling_url"]


def test_http_error_has_trailing_space():
    """http_error has trailing space for status code concatenation."""
    from config.js_i18n import get_js_labels
    for lang in ("fr", "en", "es", "pt", "de", "nl"):
        val = get_js_labels(lang)["http_error"]
        assert val.endswith(" "), f"{lang} http_error missing trailing space"


def test_rating_popup_keys_exist():
    """Rating popup keys exist in all languages."""
    from config.js_i18n import get_js_labels
    for lang in ("fr", "en", "es", "pt", "de", "nl"):
        labels = get_js_labels(lang)
        assert "rating_prompt" in labels
        assert "rating_close" in labels
        assert "rating_thanks" in labels


def test_get_js_labels_pt():
    """get_js_labels('pt') returns PT labels."""
    from config.js_i18n import get_js_labels
    labels = get_js_labels("pt")
    assert labels["locale"] == "pt-PT"
    assert "Erro" in labels["api_error"]


def test_chatbot_keys_all_langs():
    """Chatbot widget keys exist in all languages."""
    from config.js_i18n import get_js_labels
    for lang in ("fr", "en", "es", "pt", "de", "nl"):
        labels = get_js_labels(lang)
        assert "chatbot_welcome" in labels
        assert "chatbot_placeholder" in labels
        assert len(labels["chatbot_welcome"]) > 20


def test_chatbot_welcome_not_french_for_other_langs():
    """chatbot_welcome is NOT the French text for ES/PT/DE/NL."""
    from config.js_i18n import get_js_labels
    fr_welcome = get_js_labels("fr")["chatbot_welcome"]
    for lang in ("es", "pt", "de", "nl"):
        lang_welcome = get_js_labels(lang)["chatbot_welcome"]
        assert lang_welcome != fr_welcome, (
            f"{lang.upper()} chatbot_welcome is identical to FR"
        )


def test_chatbot_welcome_language_markers():
    """Each lang welcome starts with the correct greeting word."""
    from config.js_i18n import get_js_labels
    expected_starts = {
        "fr": "Bienvenue",
        "en": "Welcome",
        "es": "\u00a1Bienvenido",
        "pt": "Bem-vindo",
        "de": "Willkommen",
        "nl": "Welkom",
    }
    for lang, start in expected_starts.items():
        welcome = get_js_labels(lang)["chatbot_welcome"]
        assert welcome.startswith(start), (
            f"{lang.upper()} welcome should start with '{start}', got: {welcome[:30]}"
        )


def test_chatbot_welcome_injected_per_lang():
    """Rendered HTML contains the correct lang-specific chatbot_welcome."""
    import json
    from config.templates import render_template
    # Each lang's welcome must start with its greeting word
    greetings = {
        "fr": "Bienvenue",
        "en": "Welcome",
        "es": "Bienvenido",
        "pt": "Bem-vindo",
        "de": "Willkommen",
        "nl": "Welkom",
    }
    request = _make_request()
    for lang, greeting in greetings.items():
        resp = render_template(
            "em/historique.html", request, lang=lang, page_key="historique",
        )
        html = resp.body.decode("utf-8")
        start = html.index("window.LotoIA_i18n=") + len("window.LotoIA_i18n=")
        end = html.index(";window.LotoIA_lang")
        labels = json.loads(html[start:end])
        welcome = labels["chatbot_welcome"]
        assert greeting in welcome, (
            f"{lang.upper()} HTML welcome should contain '{greeting}', "
            f"got: {welcome[:60]}"
        )
