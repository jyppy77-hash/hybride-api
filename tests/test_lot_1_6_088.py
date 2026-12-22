"""
Tests — Lot 1.6.088 (22/12/2026) : organismes et horaires d'aide, autorités de contrôle, liens, typographie.

Tout est vérifié sur le HTML servi, dans les 6 langues :
  T1 — anciennes chaînes (D1, D2, D6, D8) absentes des pages publiques ;
  T2 — nouveaux noms, numéros, liens et horaires présents, sous le bon pays (D1 à D6, D8, D9, D11) ;
  T3 — aucune boîte d'aide vide, « gratis » jamais accolé au 1850, aucun msgstr vide pour les msgid touchés ;
  T4 — aucun texte français dans les blocs touchés hors FR ;
  T5 — id, ancres et liens externes identiques à la référence (1.6.087), sauf changements prévus ;
  T6 — pages confidentialité et fichiers du chatbot inchangés ;
  T7 — formes fautives de D7 absentes, « Guia oficial » conservé en PT.
Les catalogues sont compilés EN MÉMOIRE depuis les .po (modèle test_lot_dates_1066) : même résultat avec ou sans
.mo (le pipeline prod lance pytest sans les compiler, le staging les compile).
"""
import gettext
import hashlib
import html
import io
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
HORS_FR = LANGS[1:]
LOTO = ("/a-propos", "/disclaimer", "/faq", "/mentions-legales", "/politique-cookies")
ICAD = "https://www.icad.pt/ImageContent/Index/21?languageId=0"
BMF = ("https://www.bmf.gv.at/themen/gluecksspiel-spielerschutz/spielerschutz-hilfsangebote/"
       "hilfsangebote-bundeslaender.html")
EDPB = "https://www.edpb.europa.eu/contact/contact-dpas_en"
MSG_TEL = "Horaires du téléphone : 7j/7 de 8h à 23h"
MSG_CHAT = "Chat en ligne : 7j/7 de 12h à 19h"
MSG_AGE = ("En France, les jeux d'argent et de hasard sont <strong>strictement interdits aux moins de 18 ans</strong>.",
           "Cette règle s'applique à l'EuroMillions, au Loto, PMU, casinos, paris sportifs, etc.")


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


def _em(lang, cle):
    return EM_URLS[lang][cle]


CLES = {"avertissement": "disclaimer", "mentions": "mentions", "cookies": "cookies", "faq": "faq"}
PAGES_TOUCHEES = [("fr", p) for p in LOTO] + [(lang, _em(lang, k)) for lang in LANGS for k in CLES.values()]
PAGES_PUBLIQUES = [("fr", p) for p in (*LOTO, "/politique-confidentialite", "/accueil")]
PAGES_PUBLIQUES += [(lang, u) for lang in LANGS for u in EM_URLS[lang].values()]


def _zone(raw):
    """Contenu propre à la page : entre l'en-tête et le pied de page."""
    debut = raw.find("</header>")
    fin = raw.rfind("<footer")
    return raw[max(debut, 0):fin if fin > 0 else len(raw)]


def _texte(fragment):
    fragment = re.sub(r"<!--.*?-->|<(script|style)\b.*?</\1>", "", fragment, flags=re.S)
    fragment = re.sub(r"</?(?:p|li|h\d|div|section|ul|tr|td|th|button|title)\b[^>]*>", "\n", fragment)
    texte = html.unescape(re.sub(r"<[^>]+>", "", fragment))
    return "\n".join(t for t in (re.sub(r"\s+", " ", x).strip() for x in texte.split("\n")) if t)


def _bloc(raw, motif):
    m = re.search(motif, raw, re.S)
    assert m, motif
    return m.group(0)


def _aide(raw):
    return _bloc(raw, r'<div class="help-box">.*?</div>')


def _banniere(raw):
    return _bloc(raw, r'<div class="disclaimer-content">.*?</div>')


def _autorite(raw):
    return _bloc(raw, r'<section class="legal-section" id="donnees-personnelles">.*?</section>')


def _faq_aide(raw, lang):
    debut = html.unescape(raw).find("<strong>" + _nom_aide(lang) + "</strong>")
    assert debut > 0
    return html.unescape(raw)[debut:].split('<div class="faq-item">')[0]


def _nom_aide(lang):
    from config.templates import _GAMBLING_HELP
    return _GAMBLING_HELP[lang]["name"]


# ── T1 ────────────────────────────────────────────────────────────────────────
ANCIENNES = (
    "8h à 2h", "8h-2h", "08:00 to 02:00", "BeGambleAware", "begambleaware", "Jugar Bien", "jugarbien",
    "Jogo Responsável:", "Jogo Responsavel", "jogoresponsavel.pt", "808 200 204", "SICAD", "sicad.pt", "BZgA",
    "spielerschutz.de", "Spieler-Info", "spieler-info", "0800 1 372 700", "Gokkliniek", "gokkliniek", "078 15 13 14",
    "law-topic/data-protection_es", "law-topic/data-protection_pt",
    "protection-renforcee-contre-pistage-firefox-bureau", "protecao-melhorada-contra-rastreamento-firefox",
    "0808 2819 265",  # complément C1 : écrit 0808 281 9265
    "Gambling Act 2005", "66/2015",  # K8, K1 : ces lois ne régissent pas l'EuroMillions
)


@pytest.mark.parametrize("lang,path", PAGES_PUBLIQUES)
def test_t1_anciennes_chaines_absentes(page, lang, path):
    corps = html.unescape(page(path))
    assert not [a for a in ANCIENNES if a in corps]


@pytest.mark.parametrize("lang", LANGS)
def test_t1_anciens_msgid_retires(lang):
    for ancien in ("Horaires : 7j/7 de 8h à 2h du matin", "Chat en ligne disponible"):
        assert _catalogue(lang).get(ancien) is None
        assert f'msgid "{ancien}"' not in (ROOT / "translations" / "messages.pot").read_text(encoding="utf-8")


# ── T2 ────────────────────────────────────────────────────────────────────────
# langue -> [(pays, [éléments attendus sous ce pays : texte visible ou lien])], dans l'ordre
AIDE = {
    "en": [("United Kingdom", ["England and Scotland: GamCare", "0808 8020 133", "24/7", "https://www.gamcare.org.uk",
                            "Wales: NHS Wales Gambling Helpline", "0808 281 9265",
                            "Northern Ireland: Dunlewey", "08000 886 725"]),
           ("Ireland", ["GamblingCare", "1800 936 725", "24/7", "https://gamblingcare.ie"])],
    "es": [("España", ["FEJAR", "900 200 225", "https://fejar.org", "https://www.juegoseguro.es"])],
    "pt": [("Portugal", ["Linha Vida (ICAD)", "1414", "dias úteis, 10h-18h", ICAD])],
    "de": [("Österreich", [BMF]),
           ("Schweiz", ["SOS-Spielsucht", "0800 040 080", "24/7, kostenlos", "https://www.sos-spielsucht.ch"]),
           ("Deutschland", ["BIÖG", "0800 1 37 27 00", "https://www.check-dein-spiel.de"])],
    "nl": [("België", ["De Druglijn", "1850", "10-20 uur, behalve op feestdagen", "https://www.druglijn.be", "https://www.gokhulp.be"]),
           ("Nederland", ["Open Over Gokken", "0800 24 000 22", "24/7", "https://openovergokken.nl", "https://www.agog.nl"])],
}


@pytest.mark.parametrize("cle", ("disclaimer", "mentions"))
@pytest.mark.parametrize("lang", HORS_FR)
def test_t2_aide_par_pays(page, lang, cle):
    bloc = html.unescape(_aide(page(_em(lang, cle))))
    pos = [bloc.index(f"<strong>{pays}") for pays, _ in AIDE[lang]]
    assert pos == sorted(pos)
    for (pays, attendus), debut, fin in zip(AIDE[lang], pos, [*pos[1:], len(bloc)]):
        rang = debut
        for a in attendus:  # présents sous ce pays, et dans cet ordre
            rang = bloc.find(a, rang, fin)
            assert rang >= 0, f"{lang} {pays} : {a}"


@pytest.mark.parametrize("cle", ("disclaimer", "mentions"))
def test_t2_irlande_du_nord_sans_horaire_ni_lien(page, cle):
    lignes = [x for x in re.split(r"</li>|;(?= Northern)", _aide(page(_em("en", cle)))) if "Northern Ireland" in x]
    assert len(lignes) == 1
    assert "24/7" not in lignes[0] and "href" not in lignes[0]


@pytest.mark.parametrize("path", ("/disclaimer", EM_URLS["fr"]["disclaimer"], EM_URLS["fr"]["mentions"]))
def test_t2_horaires_fr(page, path):
    texte = _texte(_aide(page(path)))
    assert "09 74 75 13 13" in texte and "7j/7 de 8h à 23h" in texte and "7j/7 de 12h à 19h" in texte


@pytest.mark.parametrize("path,attendu", [
    ("/a-propos", "7j/7 de 8h à 23h ; chat 7j/7 de 12h à 19h"),
    ("/faq", "Horaires du téléphone : 7j/7 de 8h à 23h"),
    ("/faq", "Chat en ligne : 7j/7 de 12h à 19h"),
    ("/mentions-legales", "téléphone 7j/7, 8h-23h ; chat 7j/7, 12h-19h"),
])
def test_t2_horaires_loto(page, path, attendu):
    assert attendu in _texte(page(path))


BANNIERE = {
    "en": ("England and Scotland, GamCare 0808 8020 133; Wales, NHS 0808 281 9265; Northern Ireland, Dunlewey 08000 886 725; "
           "Ireland, GamblingCare 1800 936 725",),
    "es": ("900 200 225", "FEJAR"),
    "pt": ("1414", "Linha Vida"), "de": ("Österreich", "Schweiz", "0800 040 080", "Deutschland", "0800 1 37 27 00"),
    "nl": ("België", "1850", "Nederland", "0800 24 000 22"),
}


@pytest.mark.parametrize("lang", HORS_FR)
def test_t2_banniere(page, lang):
    texte = _texte(_banniere(page(_em(lang, "disclaimer"))))
    assert not [a for a in BANNIERE[lang] if a not in texte]


FAQ = {
    "fr": (MSG_TEL, MSG_CHAT),
    "en": ("Phone line: 24 hours a day, 7 days a week", "Online chat available"),
    "es": ("Horario de atención telefónica: consulte fejar.org", "Ayuda en línea: consulte fejar.org"),
    "pt": ("Horário do telefone: dias úteis, das 10h às 18h", "Contacto por e-mail: 1414@icad.min-saude.pt"),
    "de": ("Telefonzeiten: Montag bis Donnerstag 10-22 Uhr, Freitag bis Sonntag 10-18 Uhr (außer am 24. und 31. Dezember)",
           "Online-Beratung per Chat mit Termin, nach Anmeldung"),
    "nl": ("Telefonisch bereikbaar: 24 uur per dag, 7 dagen per week", "Chat en WhatsApp: elke dag van 8.00 tot 24.00 uur"),
}


@pytest.mark.parametrize("lang", LANGS)
def test_t2_faq_horaires_et_chat(page, lang):
    raw = page(_em(lang, "faq"))
    visible = _texte(_faq_aide(raw, lang))
    jsonld = " ".join(re.findall(r'<script type="application/ld\+json">(.*?)</script>', raw, re.S))
    jsonld = re.sub(r"\\u([0-9a-f]{4})", lambda m: chr(int(m.group(1), 16)), jsonld)
    for attendu in FAQ[lang]:
        assert attendu in visible and attendu in jsonld
    if lang in ("es", "pt"):
        assert "chat" not in visible.lower()


DSB = "https://www.dsb.gv.at/"
AUTORITES = {
    "en": ("https://ico.org.uk/make-a-complaint/", "https://www.dataprotection.ie"), "es": ("https://www.aepd.es",),
    "pt": ("https://www.cnpd.pt",), "de": (DSB, "https://www.edoeb.admin.ch/de",
           "https://www.datenschutzkonferenz-online.de/datenschutzaufsichtsbehoerden.html"),
    "nl": ("https://www.gegevensbeschermingsautoriteit.be/burger/acties/contact", "https://autoriteitpersoonsgegevens.nl"),
}


@pytest.mark.parametrize("lang", LANGS)
def test_t2_autorites(page, lang):
    liens = re.findall(r'href="(https?://[^"]+)"', _autorite(page(_em(lang, "mentions"))))
    attendus = ["https://www.cnil.fr"] + ([*AUTORITES[lang], EDPB] if lang != "fr" else [])
    assert liens == attendus


def test_t2_autorites_de_pays_nommes(page):
    texte = _texte(_autorite(page(_em("de", "mentions"))))
    assert ("Österreich: Österreichische Datenschutzbehörde (DSB); Schweiz: Eidgenössischer Datenschutz- und "
            "Öffentlichkeitsbeauftragter (EDÖB); Deutschland: Verzeichnis der deutschen") in texte


def test_t2_cookies_de_pays_nommes(page):
    raw = page(_em("de", "cookies"))
    texte = _texte(raw)
    assert ("nach der DSGVO: Österreich: Österreichische Datenschutzbehörde (DSB); Deutschland: Bundesbeauftragter für "
            "den Datenschutz und die Informationsfreiheit (BfDI)") in texte
    assert "edoeb.admin.ch" not in raw and "Schweiz" not in _texte(_zone(raw))


@pytest.mark.parametrize("lang,presents", [
    ("fr", ("https://support.mozilla.org/fr/kb/protection-renforcee-contre-pistage-firefox-ordinateur",)),
    ("en", ("https://commission.europa.eu/law/law-topic/data-protection_en",)),
    ("es", ("https://www.aepd.es", "https://support.mozilla.org/es/kb/proteccion-antirrastreo-mejorada-en-firefox-para-e")),
    ("pt", ("https://www.cnpd.pt",
            "https://support.mozilla.org/pt-PT/kb/protecao-contra-monitorizacao-melhorada-no-firefox-para-pc")),
    ("de", (DSB, "https://www.bfdi.bund.de/")),
    ("nl", ("https://www.gegevensbeschermingsautoriteit.be/", "https://autoriteitpersoonsgegevens.nl")),
])
def test_t2_cookies_liens(page, lang, presents):
    raw = page(_em(lang, "cookies"))
    assert not [u for u in presents if f'href="{u}"' not in raw]


def test_t2_cookies_loto_firefox(page):
    assert "protection-renforcee-contre-pistage-firefox-ordinateur" in page("/politique-cookies")


def test_t2_age_legal_nl(page):
    for cle in ("disclaimer", "mentions", "faq"):
        texte = _texte(page(_em("nl", cle)))
        assert "In België is EuroMillions verboden voor personen jonger dan 18 jaar." in texte, cle
        assert "Casino's, speelhallen en weddenschappen zijn verboden voor personen jonger dan 21 jaar." in texte, cle


# langue -> (lignes exactes de l'encadré « mineurs » de l'avertissement, textes interdits sur la page)
MINEURS = {
    "en": (["Gambling is strictly prohibited for persons under 18 years of age.",
            "This prohibition applies to all lottery games, including EuroMillions.",
            "EuroMillions in the UK: National Lottery etc. Act 1993."], ("Gambling Act 2005",)),
    "pt": (["Os jogos de azar são estritamente proibidos para menores de 18 anos.",
            "Esta proibição aplica-se a todos os jogos de lotaria, incluindo o EuroMillions.",
            "EuroMillions: Decreto-Lei n.º 210/2004 e Portaria n.º 1267/2004."], ("66/2015",)),
    "de": (["Glücksspiel ist für Personen unter 18 Jahren streng verboten.",
            "Dieses Verbot gilt für alle Lotteriespiele, einschließlich EuroMillions.",
            "In Deutschland: Glücksspielstaatsvertrag (GlüStV)."], ()),
    "nl": (["In België is EuroMillions verboden voor personen jonger dan 18 jaar. Casino's, speelhallen en weddenschappen "
            "zijn verboden voor personen jonger dan 21 jaar.",
            "Wet van 7 mei 1999 op de kansspelen (casino's, speelhallen en weddenschappen)."], ("alle loterijen",)),
}


@pytest.mark.parametrize("lang", sorted(MINEURS))
def test_t2_encadre_mineurs(page, lang):
    raw = page(_em(lang, "disclaimer"))
    lignes, interdits = MINEURS[lang]
    assert _texte(_bloc(raw, r'<div class="legal-disclaimer-box warning">.*?</div>')).split("\n") == lignes
    assert not [x for x in interdits if x in html.unescape(raw)]


PIED_NL = "België: De Druglijn 1850. Open Over Gokken: 0800 24 000 22"
PIED_DE = ("Österreich: Hilfsangebote der Bundesländer (www.bmf.gv.at). Schweiz: SOS-Spielsucht 0800 040 080. "
           "BIÖG-Beratungstelefon: 0800 1 37 27 00 (kostenlos).")
ACCUEIL_DE = ("BIÖG-Beratungstelefon: 0800 1 37 27 00 (kostenlos). In Österreich: Hilfsangebote der Bundesländer "
              "(www.bmf.gv.at). In der Schweiz: SOS-Spielsucht 0800 040 080.")


@pytest.mark.parametrize("lang,attendu", [("nl", PIED_NL), ("de", PIED_DE)])
def test_t2_pied_de_page(page, lang, attendu):
    raw = page(_em(lang, "mentions"))
    assert attendu in _texte(raw[raw.rfind("<footer"):])


@pytest.mark.parametrize("lang,attendu", [("nl", PIED_NL), ("de", ACCUEIL_DE)])
def test_t2_accueil(page, lang, attendu):
    raw = page(f"/{lang}/euromillions")
    assert attendu in _texte(raw[:raw.rfind("<footer")])


def test_t2_plan_du_site():
    """Pages éditoriales modifiées par le lot : date du push (à ajuster si le push glisse)."""
    from routes.sitemap import _EDITORIAL_LASTMOD
    for cle in ("/a-propos", "/faq", "faq"):
        assert _EDITORIAL_LASTMOD[cle] >= "2026-12-23", cle


def test_t2_configuration_pt_de():
    from config.js_i18n import get_js_labels
    from config.templates import _GAMBLING_HELP
    js = get_js_labels("pt")
    for url, nom in ((js["gambling_url"], js["gambling_name"]),
                     (_GAMBLING_HELP["pt"]["url"], _GAMBLING_HELP["pt"]["name"])):
        assert (url, nom) == (ICAD, "Linha Vida (ICAD)")
    assert _GAMBLING_HELP["de"]["phone"] == "0800 1 37 27 00"


DATES = {
    "fr": "23 décembre 2026", "en": "23 December 2026", "es": "23 de diciembre de 2026",
    "pt": "23 de dezembro de 2026", "de": "23. Dezember 2026", "nl": "23 december 2026",
}


@pytest.mark.parametrize("lang,path", [("fr", p) for p in ("/disclaimer", "/mentions-legales", "/politique-cookies")]
                         + [(lang, _em(lang, k)) for lang in LANGS for k in ("disclaimer", "mentions", "cookies")
                            if (lang, k) != ("en", "cookies")])
def test_t2_dates(page, lang, path):
    assert DATES[lang] in _texte(page(path))


def test_t2_date_cookies_en_inchangee(page):
    """Aucune décision ne modifie la page cookies EN : sa date reste celle du 16 novembre (règle de D11)."""
    assert "Last updated: 16 November 2026" in _texte(page(_em("en", "cookies")))


# ── T3 ────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cle", ("disclaimer", "mentions"))
@pytest.mark.parametrize("lang", LANGS)
def test_t3_aucune_boite_vide(page, lang, cle):
    raw = page(_em(lang, cle))
    boites = re.findall(r'<div class="help-box">(.*?)</div>', raw, re.S)
    assert len(boites) == 1
    for balise in ("ul", "li", "p", "h4", "a", "strong"):
        for contenu in re.findall(rf"<{balise}(?:\s[^>]*)?>(.*?)</{balise}>", boites[0], re.S):
            assert _texte(contenu), f"{lang} {cle} : <{balise}> vide"
    assert len(re.findall(r"\d", _texte(boites[0]))) >= 4
    if cle == "disclaimer":
        assert _texte(_banniere(raw)).count("\n") == 1  # titre + ligne d'aide


@pytest.mark.parametrize("path", sorted(set(EM_URLS["nl"].values())))
def test_t3_1850_jamais_gratuit(page, path):
    rx = re.compile(r"1850[^.;]*(gratis|kosteloos)|(gratis|kosteloos)[^.;]*1850", re.I)
    assert not [ligne for ligne in _texte(page(path)).split("\n") if rx.search(ligne)]


@pytest.mark.parametrize("lang", HORS_FR)
def test_t3_aucun_msgstr_vide(lang):
    for msgid in (MSG_TEL, MSG_CHAT, *MSG_AGE):
        msg = _catalogue(lang).get(msgid)
        assert msg is not None and msg.string and not msg.fuzzy, msgid


# ── T4 ────────────────────────────────────────────────────────────────────────
FRANCAIS = re.compile(
    r"\b(Horaires|Téléphone|appel|jours|Selon|Annuaire|autorités?|Besoin|Dernière|pays|aide|gratuit|confidentiel|moins"
    r"|Royaume-Uni|Irlande|Espagne|Autriche|Suisse|Allemagne|Belgique|Pays-Bas|en ligne|7j/7)\b", re.I)


@pytest.mark.parametrize("lang", HORS_FR)
def test_t4_aucun_francais(page, lang):
    dis, men, coo = (page(_em(lang, k)) for k in ("disclaimer", "mentions", "cookies"))
    blocs = {
        "banniere": _banniere(dis), "aide avertissement": _aide(dis), "aide mentions": _aide(men),
        "autorite": _autorite(men), "faq": _faq_aide(page(_em(lang, "faq")), lang),
        "guides cookies": _bloc(coo, r'<p[^>]*>[^<]*(?:RGPD|DSGVO|AVG|GDPR)[^<]*: ?.*?</p>'),
        **{f"date {n}": _bloc(r, r'<p class="legal-update">.*?</p>') for n, r in (("dis", dis), ("coo", coo))},
    }
    restes = {n: m.group(0) for n, b in blocs.items() if (m := FRANCAIS.search(_texte(b)))}
    assert not restes


# ── T5 ────────────────────────────────────────────────────────────────────────
RETIRES = {
    "https://www.begambleaware.org", "https://www.jugarbien.es", "https://www.jogoresponsavel.pt", "https://www.sicad.pt",
    "https://www.spielerschutz.de", "https://www.gokkliniek.be",
    "https://commission.europa.eu/law/law-topic/data-protection_es",
    "https://commission.europa.eu/law/law-topic/data-protection_pt",
    "https://support.mozilla.org/fr/kb/protection-renforcee-contre-pistage-firefox-bureau",
    "https://support.mozilla.org/pt-PT/kb/protecao-melhorada-contra-rastreamento-firefox",
}
AJOUTES = {u for pays in AIDE.values() for _, e in pays for u in e if u.startswith("https")} | {
    EDPB, *(u for t in AUTORITES.values() for u in t),
    "https://support.mozilla.org/fr/kb/protection-renforcee-contre-pistage-firefox-ordinateur",
    "https://support.mozilla.org/pt-PT/kb/protecao-contra-monitorizacao-melhorada-no-firefox-para-pc",
}


def _md5(valeurs):
    return hashlib.md5("\n".join(valeurs).encode("utf-8")).hexdigest()


def _empreintes(raw):
    """(id dans l'ordre, liens internes dans l'ordre, liens externes hors changements prévus) du contenu de la page."""
    zone = html.unescape(_zone(raw))
    liens = re.findall(r'<a\s[^>]*?href="([^"]*)"', zone)
    externes = {u for u in liens if u.startswith("http")} - RETIRES - AJOUTES
    return (_md5(re.findall(r'\sid="([^"]*)"', zone)), _md5([u for u in liens if not u.startswith("http")]),
            _md5(sorted(externes)))


# Relevées sur le rendu de 1.6.087 (HEAD 32ccd1b), avant toute modification du lot
EMPREINTES = {
    "/a-propos": (
        "d41d8cd98f00b204e9800998ecf8427e", "6e05c7bc054ece4332c4c10973b16a99",
        "86449b89bc138549f4c740d5a77ce137"),
    "/disclaimer": (
        "d41d8cd98f00b204e9800998ecf8427e", "ad7d4dad3c80cf8cc7883fc150738827",
        "86449b89bc138549f4c740d5a77ce137"),
    "/faq": (
        "6b6bb27684a3f3b1577cbd99f4d7fc38", "50758d4a47483ac81e05e81a151121c1",
        "86449b89bc138549f4c740d5a77ce137"),
    "/mentions-legales": (
        "d41d8cd98f00b204e9800998ecf8427e", "10b5fd76932afc20dc289a307dd26a83",
        "b638741b879250a2c4e651570e4e4cdb"),
    "/politique-cookies": (
        "530084fc340ab8b2c7b80bd1468306fd", "a8b70d0e6063f55870994997f43edae5",
        "c7750ea69bad4e8847ef3f6926ecc01f"),
    "/euromillions/avertissement": (
        "d41d8cd98f00b204e9800998ecf8427e", "b5f78a7c4162bc3086eb48722a9acb68",
        "86449b89bc138549f4c740d5a77ce137"),
    "/euromillions/mentions-legales": (
        "9e147b8bc823c3cc67094f77f2c01bf3", "4ecb7aca61c9f2f83e45dac00ecfaa3c",
        "b638741b879250a2c4e651570e4e4cdb"),
    "/euromillions/cookies": (
        "b47e61446e1405b64f96209a856a1aac", "09187552c8e03301ebe31beed93732f9",
        "c7750ea69bad4e8847ef3f6926ecc01f"),
    "/euromillions/faq": (
        "21279784d321b4b298a3f91e123322de", "c26acccc3f5325fb9c18460177bd0360",
        "86449b89bc138549f4c740d5a77ce137"),
    "/en/euromillions/disclaimer": (
        "d41d8cd98f00b204e9800998ecf8427e", "b225799e98a200dc65a15ee67e17e838",
        "d41d8cd98f00b204e9800998ecf8427e"),
    "/en/euromillions/legal-notices": (
        "9e147b8bc823c3cc67094f77f2c01bf3", "8f153f0c2218123f2dd6632d7fe17271",
        "3fead9a78b788cce9f65a936a30ff605"),
    "/en/euromillions/cookies": (
        "9c33c6972b748b8422ba976851439156", "4c1042d333b4282255e4b518b5f04db4",
        "a5262043dce59f2ba8db3a9b86e56a7c"),
    "/en/euromillions/faq": (
        "21279784d321b4b298a3f91e123322de", "59022172a43eb5a32fb7c9c9f09679a5",
        "d41d8cd98f00b204e9800998ecf8427e"),
    "/es/euromillions/aviso": (
        "d41d8cd98f00b204e9800998ecf8427e", "7e2bf5bef57312a2f7718b84b5a58729",
        "d41d8cd98f00b204e9800998ecf8427e"),
    "/es/euromillions/aviso-legal": (
        "9e147b8bc823c3cc67094f77f2c01bf3", "f48113f91d7fd52e2c6f3df37ea56b10",
        "3fead9a78b788cce9f65a936a30ff605"),
    "/es/euromillions/cookies": (
        "f72b4b751285421f4dc4f58b15febd3e", "4ad1ed25a1bbe21f693694e75a50214a",
        "b32e15fbbb968179e7ada5e0ec765777"),
    "/es/euromillions/faq": (
        "21279784d321b4b298a3f91e123322de", "6fe1296c91c18024513502ed1952a741",
        "d41d8cd98f00b204e9800998ecf8427e"),
    "/pt/euromillions/aviso": (
        "d41d8cd98f00b204e9800998ecf8427e", "d9c4a57569eb05ec2043403baf6df107",
        "d41d8cd98f00b204e9800998ecf8427e"),
    "/pt/euromillions/avisos-legais": (
        "9e147b8bc823c3cc67094f77f2c01bf3", "5150e220660dbb9503d0d58500d0d50b",
        "3fead9a78b788cce9f65a936a30ff605"),
    "/pt/euromillions/cookies": (
        "a85e65ed5cf5f88e476ce8a6ea430d7d", "92e47b5655cc409ffb00d4ff2f49dd55",
        "3c0df746b9e4c820e85f9fa457e3aeff"),
    "/pt/euromillions/faq": (
        "21279784d321b4b298a3f91e123322de", "c170bc0e5290937e87ffae4439498023",
        "d41d8cd98f00b204e9800998ecf8427e"),
    "/de/euromillions/haftungsausschluss": (
        "d41d8cd98f00b204e9800998ecf8427e", "bda15087c2d168a1bc5c02c3d0132421",
        "d41d8cd98f00b204e9800998ecf8427e"),
    "/de/euromillions/impressum": (
        "9e147b8bc823c3cc67094f77f2c01bf3", "39a0de7588201b5282726d1b67b8b882",
        "3fead9a78b788cce9f65a936a30ff605"),
    "/de/euromillions/cookies": (
        "3c4f5d6c12427ba0603c7c5c809f7559", "3c2c3da42e3050789b4d2de2ece3f93d",
        "0bb04e40b67afb728cc3ad76258163ad"),
    "/de/euromillions/faq": (
        "21279784d321b4b298a3f91e123322de", "770f7c7eff5c2508229168acf345323e",
        "d41d8cd98f00b204e9800998ecf8427e"),
    "/nl/euromillions/disclaimer": (
        "d41d8cd98f00b204e9800998ecf8427e", "19530ad9d31475517cdd2fbd06a8a0f7",
        "d41d8cd98f00b204e9800998ecf8427e"),
    "/nl/euromillions/juridische-kennisgeving": (
        "9e147b8bc823c3cc67094f77f2c01bf3", "739193426159c41a3c97b06744a9d3dc",
        "3fead9a78b788cce9f65a936a30ff605"),
    "/nl/euromillions/cookies": (
        "e33ec47fe55d684c126f9a458a6c0bce", "a3915c315640afbd6a9ec03134781117",
        "ed462d73af7effbe055fc58a5086e423"),
    "/nl/euromillions/faq": (
        "21279784d321b4b298a3f91e123322de", "216006f47e2590c1ab6699a7e169b40b",
        "d41d8cd98f00b204e9800998ecf8427e"),
}


@pytest.mark.parametrize("lang,path", PAGES_TOUCHEES)
def test_t5_ancres_et_liens(page, lang, path):
    assert _empreintes(page(path)) == EMPREINTES[path]


# ── T6 ────────────────────────────────────────────────────────────────────────
def _md5_norme(rel):
    raw = (ROOT / rel).read_bytes()
    raw = re.sub(rb'<span class="app-version">[^<]*</span>', b'<span class="app-version"></span>', raw)
    return hashlib.md5(raw.replace(b"\r", b"")).hexdigest()


def _famille(nom):
    motifs = {"services": ("services", "*chat*.py"), "routes": ("routes", "*chat*.py"), "prompts": ("prompts", "**/*")}
    dossier, motif = motifs[nom]
    fichiers = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / dossier).glob(motif)
                      if p.is_file() and "__pycache__" not in p.parts)
    return _md5([f"{rel} {_md5_norme(rel)}" for rel in fichiers])


CONFIDENTIALITE = {
    "ui/politique-confidentialite.html": "86a063d41aa08787e4848bc33b7feb8a",
    "ui/templates/em/confidentialite.html": "08a88577a20ce0d5b1a513847085620f",
}
# Le lot 089 (prompts et garde-fous du chatbot) changera ces trois empreintes
CHATBOT = {
    "services": "01c9b112233ac17c54d685e7605f6fd7",
    "routes": "64ed76f85fbb8add203916f5cc933cdf",
    "prompts": "fe1c0bc3bf27f0dd790d6d194bfb8b61",
}


@pytest.mark.parametrize("rel", sorted(CONFIDENTIALITE))
def test_t6_confidentialite_inchangee(rel):
    assert _md5_norme(rel) == CONFIDENTIALITE[rel]


@pytest.mark.parametrize("nom", ("services", "routes", "prompts"))
def test_t6_chatbot_inchange(nom):
    assert _famille(nom) == CHATBOT[nom]


# ── T7 ────────────────────────────────────────────────────────────────────────
FAUTES = {
    "es": ("Politica", "politica", "Gestion", "Guia", "Que es", "pequeno", "informacion", "navegacion", "sesion", "Tecnologias",
           "Ademas", "expiracion", "Identificacion", "Duracion", "articulo", "Proteccion", "inequivoco", "estan",
           "autenticacion", "boton", "Tambien", "Configuracion", "Atencion", "accion eliminara", "maximo", "solicitara",
           "Ultima", "ADICCION", "analisis", "estadistico", "autorizacion", "NO ESTA", "ningun", "loteria", "transaccion",
           "numeros", "numero", "combinacion", "Ningun", "Prohibicion", "anos", "regulacion", "mas", "Fijate",
           "caracteristicas", "algoritmica", "Decision", "historicos", "Calculo", "Ponderacion", "ultimos", "dispersion",
           "seleccion", "publicos", "Limitacion", "garantia", "SEGUN", "implicita", "Exclusion", "perdidas", "danos",
           "adiccion", "Aceptacion", "leido", "juridicos"),
    "pt": ("Politica", "politica", "Gestao", "O que e um", "Um cookie e um", "sitio", "informacoes", "navegacao", "sessao",
           "periodo", "proprios", "dominios", "alem", "expiracao", "Duracao", "previo", "Protecao", "utilizacao", "nao",
           "estao", "servico", "preferencias", "opcoes", "botao", "Tambem", "Definicoes", "seguranca", "permissoes",
           "Atencao", "acao ira", "Apos", "sera", "Atualizacoes", "alteracoes", "praticas", "questao", "Inteligencia",
           "Ultima", "DEPENDENCIA", "LotoIA.fr e uma", "NAO", "analise", "estatistica", "autorizacao", "transacao",
           "EuroMillions e um", "aleatorio", "numeros", "sao", "combinacao", "hipoteses", "metodo", "estrategia", "premio",
           "Escalao", "escalao", "Proibicao", "n.o", "responsavel", "caracteristicas", "algoritmica", "Decisao", "sugestoes",
           "historicos", "frequencia", "Ponderacao", "tres", "ultimos", "disponivel", "Restricoes", "impar", "padroes",
           "nao tem valor", "selecao", "pontuacoes", "publicos", "pessoal e utilizado", "Limitacao",
           "Ausencia", "TAL COMO ESTA", "Exclusao", "decisoes", "consequencias", "Aceitacao", "juridicos"),
    "de": ("gemaess", "Gemaess", "Endgeraet", "ermoeglicht", "ueber", "koennen", "Schliessen", "geloescht", "fuer",
           "Aehnliche", "beschraenkt", "Benutzeroberflaeche", "aendern", "Schaltflaeche oeffnet", "loeschen", "loescht",
           "Funktionalitaet", "beeintraechtigen", "Eintraege", "Gueltigkeitsdauer", "Aenderungen", "Datenschutzerklaerung",
           "Glucksspiel", "Kunstliche", "Kunstlichen", "Glucksspielwarnung", "GLUCKSSPIEL", "UNABHANGIGES", "ERMOGLICHT",
           "Geldeinsatze", "vollig", "zufalliges", "zukunftige", "grossere", "fur", "Minderjahrige", "einschliesslich",
           "GluStV", "Vergnugen", "konnen", "Gemass", "uber", "Vorschlage", "Haufigkeit", "verfugbarer",
           "Systembeschrankungen", "gegenuber", "Ubereinstimmung", "ausschliesslich", "Offentliche", "Haftungsbeschrankung",
           "VERFUGBARKEIT", "Gewahrleistung", "ausdrucklich", "Schaden", "erklart", "Vollahrig", "alter", "ubernehmen"),
    "nl": ("technologieen", "Technologieen", "geinformeerde", "beinvloeden", "ONAFHANKELIJK statistisch", "financiele",
           "Financiele", "officiele", "een statistisch analysetool"),
}
HEROS_FAUTES = {
    "es": ("Cuadriculas", "Analisis", "Estadisticas", "analisis", "numeros", "metodologias", "mision", "tecnica",
           "Metodologia EuroMillions", "cientifico", "loterias"),
    "pt": ("Analise", "Estatisticas", "Frequencias", "analise", "Noticias", "Atualizacoes", "lancamentos", "missao",
           "tecnica", "cientifica", "Inteligencia", "nao"),
    "de": ("Haufigkeiten", "fur", "zuganglich", "verstandlich", "Kunstliche"),
    "nl": ("officiele", "statistisch audit", "methodologieen"),
}


def _fautes(texte, formes):
    return [f for f in formes if re.search(r"(?<!\w)" + re.escape(f) + r"(?!\w)", texte)]


@pytest.mark.parametrize("lang", sorted(FAUTES))
def test_t7_formes_fautives_absentes(page, lang):
    for cle in ("disclaimer", "cookies", "mentions"):
        assert not _fautes(_texte(page(_em(lang, cle))), FAUTES[lang]), cle


@pytest.mark.parametrize("lang", sorted(HEROS_FAUTES))
def test_t7_heros(lang):
    from routes.multilang_em_pages import _HERO_TEXTS
    assert not _fautes(str(_HERO_TEXTS[lang]), HEROS_FAUTES[lang])


def test_t7_guia_oficial_pt_conserve(page):
    assert _texte(page(_em("pt", "cookies"))).count("Guia oficial") == 4
    assert _texte(page(_em("es", "cookies"))).count("Guía oficial") == 4


# ── Version ───────────────────────────────────────────────────────────────────
def test_version():
    from config.version import APP_VERSION, VERSION_DATE
    assert tuple(int(p) for p in APP_VERSION.split(".")) >= (1, 6, 88)
    assert VERSION_DATE >= "2026-12-23"
    for rel in ("ui/faq.html", "ui/politique-confidentialite.html", "ui/templates/em/_footer.html"):
        assert f'<span class="app-version">v{APP_VERSION}</span>' in (ROOT / rel).read_text(encoding="utf-8")
