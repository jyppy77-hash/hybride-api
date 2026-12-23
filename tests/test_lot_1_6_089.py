"""
Tests — Lot 1.6.089 (24/12/2026) : news « vœux de Noël » en tête de /news et des 6 pages news EuroMillions.

Tout est vérifié sur le HTML servi ; catalogues compilés EN MÉMOIRE depuis les .po (modèle test_lot_1_6_088) :
même résultat avec ou sans .mo.
"""
import gettext
import html
import io
import json
import os
import re
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from config.templates import EM_URLS

ROOT = Path(__file__).resolve().parent.parent
LANGS = ("fr", "en", "es", "pt", "de", "nl")
PAGES = [("fr", "/news")] + [(lang, EM_URLS[lang]["news"]) for lang in LANGS]
FILM = "https://www.youtube.com/shorts/qM-MePVGzNQ"
# (articles affichés, NewsArticle du JSON-LD) : valeurs du 1.6.088, plus un
NOMBRES = {"loto": (17, 10), "em": (17, 11)}

# Textes gelés (Jyppy, 23/12/2026) : date, badge, titre, P1, lien, P2
TEXTES = {
    "fr": (
        "24 décembre 2026", "Bonnes fêtes",
        "HYBRIDE vous souhaite un joyeux Noël et une belle année 2027… en vidéo",
        "HYBRIDE, le personnage de LotoIA, vient de prendre vie en vidéo. La chaîne YouTube de LotoIA, "
        "lancée en décembre, publie un court film de Noël réalisé avec l'aide de nos assistants IA : une "
        "place de village enneigée, un sapin qui s'illumine, et une petite luciole qui veille.",
        "Découvrir le film sur YouTube",
        "Toute l'équipe de LotoIA vous souhaite de belles fêtes de fin d'année et une très belle année "
        "2027. Et comme toujours : les tirages restent indépendants, aucun numéro n'est « dû » — l'analyse "
        "de l'historique sert à comprendre, pas à prédire.",
    ),
    "en": (
        "24 December 2026", "Happy holidays",
        "HYBRIDE wishes you a Merry Christmas and a happy 2027… in a short film",
        "HYBRIDE, the character of LotoIA, has just come to life on video. LotoIA's YouTube channel, "
        "launched in December, is publishing a short Christmas film made with the help of our AI "
        "assistants: a snow-covered village square, a Christmas tree lighting up, and a little firefly "
        "keeping watch.",
        "Watch the film on YouTube",
        "The whole LotoIA team wishes you a wonderful festive season and a very happy 2027. And as always: "
        'every draw is independent, no number is ever "due" — analysing past draws helps you understand, '
        "not predict.",
    ),
    "es": (
        "24 de diciembre de 2026", "Felices fiestas",
        "HYBRIDE les desea una feliz Navidad y un feliz 2027… en vídeo",
        "HYBRIDE, el personaje de LotoIA, acaba de cobrar vida en vídeo. El canal de YouTube de LotoIA, "
        "lanzado en diciembre, publica un cortometraje navideño realizado con la ayuda de nuestros "
        "asistentes de IA: una plaza de pueblo nevada, un árbol de Navidad que se ilumina y una pequeña "
        "luciérnaga que hace guardia.",
        "Ver el cortometraje en YouTube",
        "Todo el equipo de LotoIA les desea unas felices fiestas y un feliz año 2027. Y como siempre: cada "
        "sorteo es independiente, ningún número está «a punto de salir» — analizar el historial sirve para "
        "comprender, no para predecir.",
    ),
    "pt": (
        "24 de dezembro de 2026", "Boas festas",
        "O HYBRIDE deseja-te um feliz Natal e um ótimo ano de 2027… em vídeo",
        "O HYBRIDE, a personagem da LotoIA, acaba de ganhar vida em vídeo. O canal de YouTube da LotoIA, "
        "lançado em dezembro, publica uma curta-metragem de Natal realizada com a ajuda dos nossos "
        "assistentes de IA: uma praça de aldeia coberta de neve, uma árvore de Natal que se ilumina e um "
        "pequeno pirilampo de vigia.",
        "Vê o filme no YouTube",
        "Toda a equipa da LotoIA te deseja boas festas e um excelente ano de 2027. E, como sempre: cada "
        "sorteio é independente, nenhum número está «em atraso» — analisar o histórico serve para "
        "compreender, não para prever.",
    ),
    "de": (
        "24. Dezember 2026", "Frohe Feiertage",
        "HYBRIDE wünscht frohe Weihnachten und ein glückliches neues Jahr 2027 … per Video",
        "HYBRIDE, die Figur von LotoIA, ist in einem Video zum Leben erwacht. Der YouTube-Kanal von LotoIA, "
        "im Dezember gestartet, veröffentlicht einen kurzen Weihnachtsfilm, der mithilfe unserer "
        "KI-Assistenten entstanden ist: ein verschneiter Dorfplatz, ein Weihnachtsbaum, der aufleuchtet, "
        "und ein kleines Glühwürmchen, das Wache hält.",
        "Den Film auf YouTube ansehen",
        "Das ganze LotoIA-Team wünscht Ihnen schöne Feiertage und ein glückliches Jahr 2027. Und wie immer "
        "gilt: Jede Ziehung ist unabhängig, keine Zahl ist je „fällig“ — die Analyse der Vergangenheit "
        "dient dem Verstehen, nicht der Vorhersage.",
    ),
    "nl": (
        "24 december 2026", "Fijne feestdagen",
        "HYBRIDE wenst u fijne kerstdagen en een gelukkig 2027… op video",
        "HYBRIDE, het personage van LotoIA, is zojuist op video tot leven gekomen. Het YouTube-kanaal van "
        "LotoIA, in december gelanceerd, publiceert een korte kerstfilm die met de hulp van onze "
        "AI-assistenten is gemaakt: een besneeuwd dorpsplein, een kerstboom die oplicht en een klein "
        "vuurvliegje dat de wacht houdt.",
        "Bekijk de film op YouTube",
        "Het hele LotoIA-team wenst u fijne feestdagen en een gelukkig 2027. En zoals altijd: elke trekking "
        "is onafhankelijk, geen enkel nummer is ooit “aan de beurt” — het analyseren van het verleden dient "
        "om te begrijpen, niet om te voorspellen.",
    ),
}
MERCI = {
    "fr": "Merci : LotoIA grandit grâce à vous", "en": "Thank you: LotoIA is growing thanks to you",
    "es": "Gracias: LotoIA crece con ustedes", "pt": "Obrigado: a LotoIA cresce graças a vocês",
    "de": "Danke: LotoIA wächst dank Ihnen", "nl": "Bedankt: LotoIA groeit dankzij u",
}


# ── Rendu ─────────────────────────────────────────────────────────────────────
@lru_cache(maxsize=None)
def _catalogue(lang):
    from babel.messages.pofile import read_po
    with open(ROOT / "translations" / lang / "LC_MESSAGES" / "messages.po", "rb") as fh:
        return read_po(fh, locale=lang)


@lru_cache(maxsize=None)
def _traductions(lang):
    from babel.messages.mofile import write_mo
    buf = io.BytesIO()
    write_mo(buf, _catalogue(lang))
    buf.seek(0)
    return gettext.GNUTranslations(buf)


@asynccontextmanager
async def _conn():
    cursor = AsyncMock()
    cursor.fetchone = AsyncMock(return_value=None)
    cursor.fetchall = AsyncMock(return_value=[])
    cursor.close = AsyncMock()
    conn = AsyncMock()
    conn.cursor = AsyncMock(return_value=cursor)
    yield conn


@pytest.fixture(scope="module")
def page():
    env = {"DB_PASSWORD": "fake", "DB_USER": "test", "DB_NAME": "testdb", "EM_PUBLIC_ACCESS": "true"}
    with patch.dict(os.environ, env), \
            patch("fastapi.staticfiles.StaticFiles.__init__", return_value=None), \
            patch("fastapi.staticfiles.StaticFiles.__call__", return_value=None):
        import importlib
        import config.templates as tpl
        import middleware.em_access_control as em_ac
        importlib.reload(em_ac)
        import main
        importlib.reload(main)
        client = TestClient(main.app, raise_server_exceptions=False)
        cache = {}

        def get(path):
            if path not in cache:
                with patch.object(tpl, "get_translations", _traductions), patch("db_cloudsql.get_connection", _conn):
                    r = client.get(path)
                assert r.status_code == 200, f"{path} : HTTP {r.status_code}"
                cache[path] = r.text
            return cache[path]

        yield get


def _articles(raw):
    """[(classe, contenu)] dans l'ordre de la page."""
    return re.findall(r'<article class="([^"]+)">(.*?)</article>', raw, re.S)


def _texte(fragment):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", fragment))).strip()


def _nombres(path):
    return NOMBRES["loto" if path == "/news" else "em"]


# ── La news ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("lang,path", PAGES)
def test_news_en_tete_seule_vedette(page, lang, path):
    arts = _articles(page(path))
    assert [c for c, _ in arts] == ["news-post featured"] + ["news-post"] * (len(arts) - 1)
    assert len(arts) == _nombres(path)[0]
    assert f"</span> {MERCI[lang]}</h2>" in html.unescape(arts[1][1])


@pytest.mark.parametrize("lang,path", PAGES)
def test_news_textes_exacts(page, lang, path):
    date, badge, titre, p1, lien, p2 = TEXTES[lang]
    art = _articles(page(path))[0][1]
    assert _texte(re.search(r'<span class="news-date">(.*?)</span>', art).group(1)) == date
    assert _texte(re.search(r'<span class="news-tag news-tag-launch">(.*?)</span>', art).group(1)) == badge
    assert _texte(re.search(r'<h2 class="news-title">(.*?)</h2>', art).group(1)) == f"🎄 {titre}"
    assert [_texte(p) for p in re.findall(r"<p>(.*?)</p>", art, re.S)] == [p1, lien, p2]
    # rien d'autre que ces six textes : aucun reste français hors FR
    assert _texte(art) == " ".join((date, badge, f"🎄 {titre}", p1, lien, p2))


@pytest.mark.parametrize("lang,path", PAGES)
def test_lien_simple_sans_video_integree(page, lang, path):
    raw = page(path)
    art = _articles(raw)[0][1]
    assert re.findall(r"<a\b[^>]*>", art) == [f'<a href="{FILM}" target="_blank" rel="noopener">']
    assert not re.search(r"<(?:iframe|video|img|picture|source|embed|object|script|link)\b", art)
    assert "<iframe" not in raw
    # aucune ressource YouTube chargée : la seule adresse YouTube de la page est ce lien
    assert len(re.findall(r"youtu\.?be|ytimg", raw.replace(FILM, ""), re.I)) == len(re.findall(r"youtube", _texte(art), re.I))
    assert raw.count(FILM) == 1


@pytest.mark.parametrize("lang,path", PAGES)
def test_jsonld(page, lang, path):
    blocs = [json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page(path), re.S)]
    news = [n for b in blocs for n in b.get("@graph", []) if n["@type"] == "NewsArticle"]
    assert len(news) == _nombres(path)[1]
    assert (news[0]["headline"], news[0]["datePublished"], news[0]["dateModified"]) == (TEXTES[lang][2], "2026-12-24", "2026-12-24")
    assert (news[1]["headline"], news[1]["datePublished"]) == (MERCI[lang], "2026-11-14")
    assert news[0].keys() == news[1].keys()


@pytest.mark.parametrize("lang", LANGS)
def test_catalogues(lang):
    pot = (ROOT / "translations" / "messages.pot").read_text(encoding="utf-8")
    for msgid, attendu in zip(TEXTES["fr"], TEXTES[lang]):
        m = _catalogue(lang).get(msgid)
        assert m is not None and not m.fuzzy
        assert m.string == ("" if lang == "fr" else attendu)
        assert pot.count(f'msgid "{msgid}"\n') == 1


def test_version():
    from config.version import APP_VERSION, LAST_NEWS_DATE, VERSION_DATE
    assert tuple(int(p) for p in APP_VERSION.split(".")) >= (1, 6, 89)
    assert VERSION_DATE >= "2026-12-24" and LAST_NEWS_DATE >= "2026-12-24"  # LAST_NEWS_DATE = plan du site
    for rel in ("ui/news.html", "ui/templates/em/_footer.html"):
        assert f'<span class="app-version">v{APP_VERSION}</span>' in (ROOT / rel).read_text(encoding="utf-8")
