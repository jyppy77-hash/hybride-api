"""
Jinja2 template engine for LotoIA EuroMillions pages.
Thread-safe i18n via ContextVar — NO per-request install_gettext_translations.
Uses install_gettext_callables so _() reads ctx_lang at render time.
"""
import os

from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup
from fastapi.responses import HTMLResponse
from starlette.requests import Request

from config.i18n import ctx_lang, get_translations, SUPPORTED_LANGS, DEFAULT_LANG
from config.js_i18n import get_js_labels
from config import killswitch
from services.date_format import format_date_num, format_datetime_num

# ── Paths ────────────────────────────────────────────────────────────────
_ROOT = os.path.dirname(os.path.dirname(__file__))
TEMPLATES_DIR = os.path.join(_ROOT, "ui", "templates")
BASE_URL = "https://lotoia.fr"

# ── SEO constants ────────────────────────────────────────────────────────
MIN_REVIEWS_FOR_RATING = 5  # Minimum reviews to show AggregateRating in JSON-LD

# ── Thread-safe gettext callables (read ctx_lang at render time) ─────────

def _gettext(message: str) -> str:
    lang = ctx_lang.get()
    return get_translations(lang).gettext(message)


def _ngettext(singular: str, plural: str, n: int) -> str:
    lang = ctx_lang.get()
    return get_translations(lang).ngettext(singular, plural, n)


# ── Jinja2 Environment ──────────────────────────────────────────────────

env = Environment(
    loader=FileSystemLoader(TEMPLATES_DIR),
    autoescape=True,
    extensions=["jinja2.ext.i18n"],
)
env.install_gettext_callables(_gettext, _ngettext, newstyle=False)
env.globals["MIN_REVIEWS_FOR_RATING"] = MIN_REVIEWS_FOR_RATING
# 1.6.066 — dates numériques JJ/MM/AAAA (gabarits admin). Jamais sur un value= d'<input type="date"> (ISO requis).
env.filters["date_num"] = format_date_num
env.filters["datetime_num"] = format_datetime_num

# ── URL maps per language ────────────────────────────────────────────────

EM_URLS = {
    "fr": {
        "home":         "/euromillions",
        "accueil":      "/euromillions",
        "simulateur":   "/euromillions/simulateur",
        "generateur":   "/euromillions/generateur",
        "statistiques": "/euromillions/statistiques",
        "historique":   "/euromillions/historique",
        "news":         "/euromillions/news",
        "faq":          "/euromillions/faq",
        "mentions":         "/euromillions/mentions-legales",
        "confidentialite":  "/euromillions/confidentialite",
        "cookies":          "/euromillions/cookies",
        "disclaimer":       "/euromillions/avertissement",
        "a_propos":         "/euromillions/a-propos",
        "moteur":           "/euromillions/moteur",
        "methodologie":     "/euromillions/methodologie",
        "ia":               "/euromillions/intelligence-artificielle",
        "hybride_page":     "/euromillions/hybride",
        "paires":           "/euromillions/paires",
    },
    "en": {
        "home":         "/en/euromillions",
        "accueil":      "/en/euromillions",
        "simulateur":   "/en/euromillions/simulator",
        "generateur":   "/en/euromillions/generator",
        "statistiques": "/en/euromillions/statistics",
        "historique":   "/en/euromillions/history",
        "news":         "/en/euromillions/news",
        "faq":          "/en/euromillions/faq",
        "mentions":         "/en/euromillions/legal-notices",
        "confidentialite":  "/en/euromillions/privacy",
        "cookies":          "/en/euromillions/cookies",
        "disclaimer":       "/en/euromillions/disclaimer",
        "a_propos":         "/en/euromillions/about",
        "moteur":           "/en/euromillions/engine",
        "methodologie":     "/en/euromillions/methodology",
        "ia":               "/en/euromillions/artificial-intelligence",
        "hybride_page":     "/en/euromillions/hybride",
        "paires":           "/en/euromillions/pairs",
    },
    "pt": {
        "home":         "/pt/euromillions",
        "accueil":      "/pt/euromillions",
        "simulateur":   "/pt/euromillions/simulador",
        "generateur":   "/pt/euromillions/gerador",
        "statistiques": "/pt/euromillions/estatisticas",
        "historique":   "/pt/euromillions/historico",
        "news":         "/pt/euromillions/noticias",
        "faq":          "/pt/euromillions/faq",
        "mentions":         "/pt/euromillions/avisos-legais",
        "confidentialite":  "/pt/euromillions/privacidade",
        "cookies":          "/pt/euromillions/cookies",
        "disclaimer":       "/pt/euromillions/aviso",
        "a_propos":         "/pt/euromillions/sobre",
        "moteur":           "/pt/euromillions/motor",
        "methodologie":     "/pt/euromillions/metodologia",
        "ia":               "/pt/euromillions/inteligencia-artificial",
        "hybride_page":     "/pt/euromillions/hybride",
        "paires":           "/pt/euromillions/pares",
    },
    "es": {
        "home":         "/es/euromillions",
        "accueil":      "/es/euromillions",
        "simulateur":   "/es/euromillions/simulador",
        "generateur":   "/es/euromillions/generador",
        "statistiques": "/es/euromillions/estadisticas",
        "historique":   "/es/euromillions/historial",
        "news":         "/es/euromillions/noticias",
        "faq":          "/es/euromillions/faq",
        "mentions":         "/es/euromillions/aviso-legal",
        "confidentialite":  "/es/euromillions/privacidad",
        "cookies":          "/es/euromillions/cookies",
        "disclaimer":       "/es/euromillions/aviso",
        "a_propos":         "/es/euromillions/acerca-de",
        "moteur":           "/es/euromillions/motor",
        "methodologie":     "/es/euromillions/metodologia",
        "ia":               "/es/euromillions/inteligencia-artificial",
        "hybride_page":     "/es/euromillions/hybride",
        "paires":           "/es/euromillions/pares",
    },
    "de": {
        "home":         "/de/euromillions",
        "accueil":      "/de/euromillions",
        "simulateur":   "/de/euromillions/simulator",
        "generateur":   "/de/euromillions/generator",
        "statistiques": "/de/euromillions/statistiken",
        "historique":   "/de/euromillions/ziehungen",
        "news":         "/de/euromillions/nachrichten",
        "faq":          "/de/euromillions/faq",
        "mentions":         "/de/euromillions/impressum",
        "confidentialite":  "/de/euromillions/datenschutz",
        "cookies":          "/de/euromillions/cookies",
        "disclaimer":       "/de/euromillions/haftungsausschluss",
        "a_propos":         "/de/euromillions/ueber-uns",
        "moteur":           "/de/euromillions/engine",
        "methodologie":     "/de/euromillions/methodik",
        "ia":               "/de/euromillions/kuenstliche-intelligenz",
        "hybride_page":     "/de/euromillions/hybride",
        "paires":           "/de/euromillions/paare",
    },
    "nl": {
        "home":         "/nl/euromillions",
        "accueil":      "/nl/euromillions",
        "simulateur":   "/nl/euromillions/simulator",
        "generateur":   "/nl/euromillions/generator",
        "statistiques": "/nl/euromillions/statistieken",
        "historique":   "/nl/euromillions/geschiedenis",
        "news":         "/nl/euromillions/nieuws",
        "faq":          "/nl/euromillions/faq",
        "mentions":         "/nl/euromillions/juridische-kennisgeving",
        "confidentialite":  "/nl/euromillions/privacy",
        "cookies":          "/nl/euromillions/cookies",
        "disclaimer":       "/nl/euromillions/disclaimer",
        "a_propos":         "/nl/euromillions/over-ons",
        "moteur":           "/nl/euromillions/motor",
        "methodologie":     "/nl/euromillions/methodologie",
        "ia":               "/nl/euromillions/kunstmatige-intelligentie",
        "hybride_page":     "/nl/euromillions/hybride",
        "paires":           "/nl/euromillions/paren",
    },
}

# Reverse mapping for lang switch: page_key → other-lang URL
# FR → EN toggle; all other langs → FR
_LANG_SWITCH = {"fr": {k: EM_URLS["en"][k] for k in EM_URLS["en"]}}
for _lc in EM_URLS:
    if _lc != "fr":
        _LANG_SWITCH[_lc] = {k: EM_URLS["fr"][k] for k in EM_URLS["fr"]}

# Lang switch labels, titles & flags
_LANG_SWITCH_META = {
    "fr": {"label": "FR", "title": "Version française", "flag": "\U0001f1eb\U0001f1f7"},
    "en": {"label": "EN", "title": "English version", "flag": "\U0001f1ec\U0001f1e7"},
    "es": {"label": "ES", "title": "Versión en español", "flag": "\U0001f1ea\U0001f1f8"},
    "pt": {"label": "PT", "title": "Versão em português", "flag": "\U0001f1f5\U0001f1f9"},
    "de": {"label": "DE", "title": "Deutsche Version", "flag": "\U0001f1e9\U0001f1ea"},
    "nl": {"label": "NL", "title": "Nederlandse versie", "flag": "\U0001f1f3\U0001f1f1"},
}


def _build_lang_switches(current_lang: str, page_key: str) -> list[dict]:
    """Build list of lang switch buttons for all enabled langs except current."""
    from config import killswitch
    switches = []
    for lc in killswitch.ENABLED_LANGS:
        if lc == current_lang:
            continue
        url = EM_URLS.get(lc, {}).get(page_key, "/")
        meta = _LANG_SWITCH_META.get(lc, {"label": lc.upper(), "title": lc})
        switches.append({
            "url": url,
            "label": meta["label"],
            "title": meta["title"],
        })
    return switches


def _build_all_lang_switches(current_lang: str, page_key: str) -> list[dict]:
    """Build list of ALL enabled langs with flags, marking current."""
    from config import killswitch
    switches = []
    for lc in killswitch.ENABLED_LANGS:
        url = EM_URLS.get(lc, {}).get(page_key, "/")
        meta = _LANG_SWITCH_META.get(lc, {"label": lc.upper(), "title": lc, "flag": ""})
        switches.append({
            "url": url,
            "label": meta["label"],
            "title": meta["title"],
            "flag": meta.get("flag", ""),
            "current": lc == current_lang,
        })
    return switches

# ── Hreflang helpers ─────────────────────────────────────────────────────
# NOTE: Cette fonction génère les hreflang dynamiquement pour les templates
# Jinja2 (ES/PT/DE/NL). Les pages EM statiques FR (ui/em/) et EN
# (ui/en/euromillions/) ont des hreflang HARDCODÉS dans le HTML.
# Si une langue est ajoutée/retirée dans killswitch.ENABLED_LANGS,
# les fichiers statiques doivent être mis à jour manuellement.

def hreflang_tags(page_key: str) -> list[dict]:
    """Return hreflang link data [{lang, url}, ...] for a page.
    Only includes languages present in killswitch.ENABLED_LANGS."""
    tags = []
    for lc in killswitch.ENABLED_LANGS:
        url = EM_URLS.get(lc, {}).get(page_key)
        if url:
            tags.append({"lang": lc, "url": f"{BASE_URL}{url}"})
    # STRATÉGIE x-default (documentée — ne pas modifier sans analyse SEO) :
    # - Pages EM : x-default → FR (marché principal, contenu de référence)
    # - Launcher : x-default → /fr (constante LAUNCHER_X_DEFAULT_URL, routes/launcher.py)
    # - Pages Loto : x-default → FR (FR-only, auto-référentiel dans les HTML)
    # Cohérent avec la recommandation Google : x-default = version "catch-all"
    # pour les users dont la langue n'est pas dans la liste hreflang.
    fr_url = EM_URLS["fr"].get(page_key)
    if fr_url:
        tags.append({"lang": "x-default", "url": f"{BASE_URL}{fr_url}"})
    return tags


# ── Gambling help per language ───────────────────────────────────────────

_GAMBLING_HELP = {
    # Organisme + URL + numéro d'aide jeu responsable, par langue (sources officielles
    # vérifiées 01/06/2026). Le numéro est centralisé ici (plus de hard-code dans les msgid).
    "fr": {
        "url":  "https://www.joueurs-info-service.fr",
        "name": "Joueurs Info Service",
        "phone": "09 74 75 13 13",
        "phone_note": "appel non surtaxé",
    },
    "en": {
        "url":  "https://www.gamcare.org.uk",
        "name": "GamCare",
        "phone": "0808 8020 133",
        "phone_note": "freephone",
    },
    "pt": {
        "url":  "https://www.icad.pt/ImageContent/Index/21?languageId=0",
        "name": "Linha Vida (ICAD)",
        "phone": "1414",
        "phone_note": "chamada gratuita",
    },
    "es": {
        "url":  "https://fejar.org",
        "name": "FEJAR",
        "phone": "900 200 225",
        "phone_note": "llamada gratuita",
    },
    "de": {
        "url":  "https://www.check-dein-spiel.de",
        "name": "BIÖG",
        "phone": "0800 1 37 27 00",
        "phone_note": "kostenlos",
    },
    "nl": {
        "url":  "https://openovergokken.nl",
        "name": "Open Over Gokken",
        "phone": "0800 24 000 22",
        "phone_note": "gratis",
    },
}

# ── Lexique PDF per language ─────────────────────────────────────────────

_LEXIQUE_PDF = {
    # Nom du fichier lexique/glossaire servi sous /ui/static/, par langue.
    # Les noms diffèrent par langue (lexique/glossary/glosario/...) — mapping
    # explicite obligatoire, pas de f-string lexique-{lang}.pdf.
    "fr": "lexique-lotoia-fr.pdf",
    "en": "glossary-lotoia-en.pdf",
    "es": "glosario-lotoia-es.pdf",
    "pt": "glossario-lotoia-pt.pdf",
    "de": "glossar-lotoia-de.pdf",
    "nl": "glossarium-lotoia-nl.pdf",
}

# ── OG locale per language ───────────────────────────────────────────────

_OG_LOCALE = {
    "fr": "fr_FR", "en": "en_GB", "pt": "pt_PT",
    "es": "es_ES", "de": "de_DE", "nl": "nl_NL",
}

# ── Date locale per language (JS Intl) ───────────────────────────────────

_DATE_LOCALE = {
    "fr": "fr-FR", "en": "en-GB", "pt": "pt-PT",
    "es": "es-ES", "de": "de-DE", "nl": "nl-NL",
}

# ── render_template ──────────────────────────────────────────────────────

def render_template(
    template_name: str,
    request: Request,
    lang: str = "fr",
    page_key: str = "home",
    **extra,
) -> HTMLResponse:
    """
    Render a Jinja2 template with full i18n context.

    Args:
        template_name: path relative to ui/templates/ (e.g. "em/historique.html")
        request: Starlette Request object
        lang: "fr" or "en"
        page_key: identifier for hreflang + active-nav ("accueil","generateur",...)
        **extra: additional template variables
    """
    token = ctx_lang.set(lang)
    try:
        is_fr = (lang == "fr")
        urls = EM_URLS.get(lang, EM_URLS["fr"])
        help_info = _GAMBLING_HELP.get(lang, _GAMBLING_HELP["fr"])

        ctx = {
            # Core
            "lang": lang,
            "request": request,
            "page_key": page_key,
            "active_page": page_key,

            # URLs
            "urls": urls,
            "em_base": urls["home"],
            "base_url": BASE_URL,
            "canonical_url": f"{BASE_URL}{urls.get(page_key, '/')}",
            "hreflang_tags": hreflang_tags(page_key),

            # Lang switches (one button per other enabled language)
            "lang_switches": _build_lang_switches(lang, page_key),

            # Mobile lang selector (all langs with flags, current marked)
            "all_lang_switches": _build_all_lang_switches(lang, page_key),
            "lang_flag": _LANG_SWITCH_META.get(lang, {}).get("flag", ""),

            # OG & locale
            "og_locale": _OG_LOCALE.get(lang, "fr_FR"),
            "date_locale": _DATE_LOCALE.get(lang, "fr-FR"),

            # JS paths — chatbot per language (S01: full E4 coverage)
            "chatbot_js": {
                "en": "/ui/en/euromillions/static/hybride-chatbot-em-en.js?v=1.5",
                "es": "/ui/static/hybride-chatbot-em-es.js?v=1.6",
                "pt": "/ui/static/hybride-chatbot-em-pt.js?v=1.6",
                "de": "/ui/static/hybride-chatbot-em-de.js?v=1.6",
                "nl": "/ui/static/hybride-chatbot-em-nl.js?v=1.6",
            }.get(lang, "/ui/static/hybride-chatbot-em.js?v=1.6"),
            "rating_js": "/ui/static/rating-popup.js?v=10",

            # Gambling help
            "gambling_help_url": help_info["url"],
            "gambling_help_name": help_info["name"],
            "gambling_help_phone": help_info["phone"],
            "gambling_help_phone_note": help_info["phone_note"],

            # Lexique PDF (per-language file, see _LEXIQUE_PDF)
            "lexique_pdf_url": f"/ui/static/{_LEXIQUE_PDF.get(lang, _LEXIQUE_PDF['fr'])}",

            # Nav scroll (off by default, pages override)
            "include_nav_scroll": False,

            # JS i18n labels (window.LotoIA_i18n)
            "js_labels": get_js_labels(lang),

            # Default JS paths (pages may override via **extra)
            "app_js": "/ui/static/app-em.js?v=12",
            "simulateur_js": "/ui/static/simulateur-em.js?v=11",
            "sponsor_js": "/ui/static/em/sponsor-popup-em.js?v=11",
            "sponsor75_js": "/ui/static/sponsor-popup75-em.js?v=15",
            "faq_js": "/ui/static/faq-em.js?v=7",

            # Page overrides
            **extra,
        }

        template = env.get_template(template_name)
        html = template.render(**ctx)
        return HTMLResponse(content=html)
    finally:
        ctx_lang.reset(token)
