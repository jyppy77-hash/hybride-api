"""
Routes — Multilingual EuroMillions HTML pages (PT/ES/DE/NL).
Factory-based route generation: same Jinja2 templates as FR/EN,
with kill switch check (redirect to FR if language disabled).
"""
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
import db_cloudsql

from config.templates import render_template, EM_URLS
from config import killswitch
from services.em_rating import fetch_em_rating

router = APIRouter()

# ── Hero texts per language ──────────────────────────────────────────────

_HERO_TEXTS = {
    "pt": {
        "generateur": ("Explorador de Grelhas EuroMillions",
                       "Análise estatística baseada nos sorteios oficiais EuroMillions"),
        "simulateur": ("Análise de Grelha EuroMillions",
                       "Componha a sua grelha e obtenha uma auditoria estatística descritiva"),
        "statistiques": ("Estatísticas EuroMillions",
                         "Frequências, tendências e análise dos números e estrelas"),
        "historique": ("Histórico de Sorteios EuroMillions",
                       "Pesquise um sorteio EuroMillions por data"),
        "faq": ("FAQ EuroMillions",
                "Todas as respostas sobre a análise EuroMillions"),
        "news": ("Notícias EuroMillions",
                 "Atualizações, metodologias e lançamentos do motor EuroMillions"),
        "a_propos": ("Sobre a LotoIA EuroMillions",
                     "A nossa missão: tornar as estatísticas acessíveis e compreensíveis"),
        "moteur": ("Motor HYBRIDE EuroMillions",
                   "Arquitetura técnica e algoritmos de análise"),
        "methodologie": ("Metodologia EuroMillions",
                         "A nossa abordagem científica da análise estatística"),
        "ia": ("EuroMillions e Inteligência Artificial",
               "O que a IA pode — e não pode — fazer pelas lotarias"),
        "hybride_page": ("Chatbot HYBRIDE EuroMillions",
                         "IA conversacional baseada em dados reais"),
        "paires": ("Pares EuroMillions — Co-ocorrências",
                   "Classificação hot/cold e pesquisa interativa de pares de bolas e estrelas"),
    },
    "es": {
        "generateur": ("Explorador de Cuadrículas EuroMillions",
                       "Análisis estadístico basado en los sorteos oficiales EuroMillions"),
        "simulateur": ("Análisis de Cuadrícula EuroMillions",
                       "Componga su cuadrícula y obtenga una auditoría estadística descriptiva"),
        "statistiques": ("Estadísticas EuroMillions",
                         "Frecuencias, tendencias y análisis de números y estrellas"),
        "historique": ("Historial de Sorteos EuroMillions",
                       "Busque un sorteo EuroMillions por fecha"),
        "faq": ("FAQ EuroMillions",
                "Todas las respuestas sobre el análisis EuroMillions"),
        "news": ("Noticias EuroMillions",
                 "Actualizaciones, metodologías y lanzamientos del motor EuroMillions"),
        "a_propos": ("Acerca de LotoIA EuroMillions",
                     "Nuestra misión: hacer las estadísticas accesibles y comprensibles"),
        "moteur": ("Motor HYBRIDE EuroMillions",
                   "Arquitectura técnica y algoritmos de análisis"),
        "methodologie": ("Metodología EuroMillions",
                         "Nuestro enfoque científico del análisis estadístico"),
        "ia": ("EuroMillions e Inteligencia Artificial",
               "Lo que la IA puede — y no puede — hacer por las loterías"),
        "hybride_page": ("Chatbot HYBRIDE EuroMillions",
                         "IA conversacional basada en datos reales"),
        "paires": ("Pares EuroMillions — Co-ocurrencias",
                   "Clasificación hot/cold y búsqueda interactiva de pares de bolas y estrellas"),
    },
    "de": {
        "generateur": ("EuroMillions Raster-Explorer",
                       "Statistische Analyse basierend auf offiziellen EuroMillions-Ziehungen"),
        "simulateur": ("EuroMillions Raster-Analyse",
                       "Erstellen Sie Ihr Raster und erhalten Sie ein statistisches Audit"),
        "statistiques": ("EuroMillions Statistiken",
                         "Häufigkeiten, Trends und Analyse der Zahlen und Sterne"),
        "historique": ("EuroMillions Ziehungsverlauf",
                       "Suchen Sie eine EuroMillions-Ziehung nach Datum"),
        "faq": ("EuroMillions FAQ",
                "Alle Antworten zur EuroMillions-Analyse"),
        "news": ("EuroMillions Nachrichten",
                 "Updates, Methoden und Motor-Releases für EuroMillions"),
        "a_propos": ("Über LotoIA EuroMillions",
                     "Unsere Mission: Statistiken zugänglich und verständlich machen"),
        "moteur": ("HYBRIDE Engine EuroMillions",
                   "Technische Architektur und Analysealgorithmen"),
        "methodologie": ("EuroMillions Methodik",
                         "Unser wissenschaftlicher Ansatz der statistischen Analyse"),
        "ia": ("EuroMillions und Künstliche Intelligenz",
               "Was KI für Lotterien leisten kann — und was nicht"),
        "hybride_page": ("HYBRIDE Chatbot EuroMillions",
                         "Konversations-KI basierend auf realen Daten"),
        "paires": ("EuroMillions Paare — Häufigkeitsanalyse",
                   "Hot/Cold-Ranking und interaktive Paarsuche für Kugeln und Sterne"),
    },
    "nl": {
        "generateur": ("EuroMillions Rooster Verkenner",
                       "Statistische analyse op basis van officiële EuroMillions-trekkingen"),
        "simulateur": ("EuroMillions Rooster Analyse",
                       "Stel uw rooster samen en ontvang een statistische audit"),
        "statistiques": ("EuroMillions Statistieken",
                         "Frequenties, trends en analyse van nummers en sterren"),
        "historique": ("EuroMillions Trekkingsgeschiedenis",
                       "Zoek een EuroMillions-trekking op datum"),
        "faq": ("EuroMillions FAQ",
                "Alle antwoorden over de EuroMillions-analyse"),
        "news": ("EuroMillions Nieuws",
                 "Updates, methodologieën en motor-releases voor EuroMillions"),
        "a_propos": ("Over LotoIA EuroMillions",
                     "Onze missie: statistieken toegankelijk en begrijpelijk maken"),
        "moteur": ("HYBRIDE Motor EuroMillions",
                   "Technische architectuur en analyse-algoritmen"),
        "methodologie": ("EuroMillions Methodologie",
                         "Onze wetenschappelijke benadering van statistische analyse"),
        "ia": ("EuroMillions en Kunstmatige Intelligentie",
               "Wat AI wel — en niet — kan doen voor loterijen"),
        "hybride_page": ("HYBRIDE Chatbot EuroMillions",
                         "Conversationele AI gebaseerd op echte data"),
        "paires": ("EuroMillions Paren — Co-voorkomens",
                   "Hot/cold-ranglijst en interactief zoeken van nummerparen en sterren"),
    },
}

# ── Page definitions ─────────────────────────────────────────────────────
# (page_key, template, base_extra)

_PAGE_DEFS = [
    ("accueil", "em/accueil.html", {
        "nav_back_url": "/",
        "body_class": "accueil-page em-page",
        "show_disclaimer_link": True,
    }),
    ("generateur", "em/generateur.html", {
        "body_class": "loto-page em-page",
        "include_nav_scroll": True,
        "show_disclaimer_link": True,
        "hero_icon": "\u2b50",
    }),
    ("simulateur", "em/simulateur.html", {
        "body_class": "simulator-page em-page",
        "include_nav_scroll": True,
        "hero_icon": "\u2b50",
    }),
    ("statistiques", "em/statistiques.html", {
        "include_nav_scroll": True,
        "show_disclaimer_link": True,
        "hero_icon": "\U0001f4ca",
    }),
    ("historique", "em/historique.html", {
        "hero_icon": "\U0001f4c5",
        "footer_style": "margin-top: 48px;",
    }),
    ("faq", "em/faq.html", {
        "hero_icon": "\u2753",
    }),
    ("news", "em/news.html", {
        "include_nav_scroll": True,
        "hero_icon": "\U0001f4f0",
    }),
    # Content pages
    ("moteur", "em/moteur.html", {
        "body_class": "subpage em-page",
        "include_nav_scroll": True,
        "hero_icon": "\u2699\ufe0f",
    }),
    ("methodologie", "em/methodologie.html", {
        "body_class": "subpage em-page",
        "include_nav_scroll": True,
        "hero_icon": "\U0001f4d0",
    }),
    ("a_propos", "em/a-propos.html", {
        "body_class": "subpage em-page",
        "include_nav_scroll": True,
        "hero_icon": "\u2139\ufe0f",
    }),
    ("ia", "em/euromillions-ia.html", {
        "body_class": "subpage em-page",
        "include_nav_scroll": True,
        "hero_icon": "\U0001f916",
    }),
    ("hybride_page", "em/hybride.html", {
        "body_class": "subpage em-page",
        "include_nav_scroll": True,
        "hero_icon": "\U0001f916",
    }),
    ("paires", "em/paires.html", {
        "body_class": "subpage em-page",
        "include_nav_scroll": True,
        "hero_icon": "\U0001f517",
    }),
    # Legal pages
    ("mentions", "em/mentions-legales.html", {
        "body_class": "subpage legal-page em-page",
    }),
    ("confidentialite", "em/confidentialite.html", {
        "body_class": "subpage legal-page em-page",
    }),
    ("cookies", "em/cookies.html", {
        "body_class": "subpage legal-page em-page",
    }),
    ("disclaimer", "em/disclaimer.html", {
        "body_class": "subpage legal-page em-page",
        "show_disclaimer_link": True,
    }),
]


# ── Route factory ────────────────────────────────────────────────────────

def _make_handler(lang_code, page_key, template, extra):
    """Create a standard page handler with kill switch check."""
    async def handler(request: Request):
        if lang_code not in killswitch.ENABLED_LANGS:
            return RedirectResponse(url=EM_URLS["fr"][page_key], status_code=302, headers={"Cache-Control": "no-cache, no-store"})
        return render_template(template, request, lang=lang_code, page_key=page_key, **extra)
    handler.__name__ = f"{lang_code}_em_{page_key}"
    handler.__doc__ = f"EuroMillions {lang_code.upper()} — {page_key}"
    return handler


def _make_accueil_handler(lang_code, page_key, template, extra):
    """Create accueil handler with AggregateRating + kill switch check."""
    async def handler(request: Request):
        if lang_code not in killswitch.ENABLED_LANGS:
            return RedirectResponse(url=EM_URLS["fr"][page_key], status_code=302, headers={"Cache-Control": "no-cache, no-store"})
        # 1.6.067 — toutes les sources EM (services/em_rating.py)
        em_rating_value, em_rating_count = await fetch_em_rating(db_cloudsql)
        return render_template(
            template, request, lang=lang_code, page_key=page_key,
            em_rating_value=em_rating_value, em_rating_count=em_rating_count,
            **extra,
        )
    handler.__name__ = f"{lang_code}_em_{page_key}"
    handler.__doc__ = f"EuroMillions {lang_code.upper()} — {page_key}"
    return handler


def _make_db_handler(lang_code, page_key, template, extra):
    """Create handler with DB tirages count + kill switch check."""
    async def handler(request: Request):
        if lang_code not in killswitch.ENABLED_LANGS:
            return RedirectResponse(url=EM_URLS["fr"][page_key], status_code=302, headers={"Cache-Control": "no-cache, no-store"})
        try:
            total = await db_cloudsql.get_em_tirages_count()
        except Exception:
            total = 0
        return render_template(
            template, request, lang=lang_code, page_key=page_key,
            em_db_total=total, **extra,
        )
    handler.__name__ = f"{lang_code}_em_{page_key}"
    handler.__doc__ = f"EuroMillions {lang_code.upper()} — {page_key}"
    return handler


def _register_routes():
    """Register routes for PT/ES/DE/NL with closure binding."""
    for lang_code in ("pt", "es", "de", "nl"):
        urls = EM_URLS.get(lang_code)
        if not urls:
            continue

        hero_texts = _HERO_TEXTS.get(lang_code, {})

        for page_key, template, base_extra in _PAGE_DEFS:
            path = urls[page_key]
            extra = {**base_extra}

            # Inject hero texts if available
            hero = hero_texts.get(page_key)
            if hero:
                extra["hero_title"] = hero[0]
                extra["hero_subtitle"] = hero[1]

            if page_key == "accueil":
                handler = _make_accueil_handler(lang_code, page_key, template, extra)
            elif page_key in ("faq", "ia", "hybride_page"):
                handler = _make_db_handler(lang_code, page_key, template, extra)
            else:
                handler = _make_handler(lang_code, page_key, template, extra)

            router.add_api_route(
                path, handler, methods=["GET"], include_in_schema=False,
            )


_register_routes()
