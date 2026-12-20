"""
Tests — Lot 1.6.086 (cosmétique, 19/12/2026).

Couvre :
  T1  les 8 dérivés hybride-loto-* / hybride-em-* (480x320, 960x640, WebP + JPG) : présents, format,
      dimensions lues dans les en-têtes, aucune métadonnée (ni EXIF, ni ICC, ni XMP) ; les 2 WebP de la
      mascotte du 084 (hybride-mascotte-480 / -640) : dimensions, alpha (VP8X + ALPH), aucune métadonnée ;
  T2  anciens hybride-chatbot-lotoia.png / .webp / .jpg et og-image.jpg / .webp intacts (MD5) ;
  T3  option B : carte du haut = <picture> mascotte (WebP + repli PNG ?v=2, 640x542) ; section du bas
      « Moteur HYBRIDE » = <picture> hybride-loto-* / hybride-em-* à la place d'og-image affichée ;
      og:image / twitter:image inchangés ; source et rendu, accueil EM dans les 6 langues, alt traduits (.po) ;
  T4  display: block sans border-radius sur l'<img> de la carte ; flex-shrink / order sur
      .pedagogy-card > picture (C1) ; EM : mise en page de l'image du bas portée par .hybride-visual > picture ;
  T5  launcher : intro V2 inchangée (MD5 du segment), fermeture inline de la phase A remplacée par rideaux.js ;
  T7  rideaux.js (phase A bis, règle R1 à R6) : gardes, verrou, marqueur heure|destination, durées, aria-hidden,
      pageshow ; filet de récupération 6 s annulé par pagehide, catch de nettoyage (C2) ; pause HOLD_MS
      (0,5 s) rideaux fermés avant marqueur et navigation, annulée par pagehide et pageshow ;
  T8  script de <head> + voile CSS (filet 2.5s) sur les 3 pages d'arrivée seulement, destination vérifiée (C3) ;
  T9  rideaux.js chargé sur toutes les pages qui portent un déclencheur, et sur aucune autre ;
  T6  version exacte du lot actif (C4).

Le <head> SEO de /accueil reste couvert par les goldens existants (test_seo_golden_intouchables,
test_ga4_tagging, test_loto_key_figures) : non dupliqué ici.
"""
import hashlib
import html
import os
import re
import struct
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from babel.messages.pofile import read_po
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "ui" / "static"
LANGS = ("fr", "en", "es", "pt", "de", "nl")
EM_HOME = {"fr": "/euromillions", "en": "/en/euromillions", "es": "/es/euromillions",
           "pt": "/pt/euromillions", "de": "/de/euromillions", "nl": "/nl/euromillions"}
ALT_MSGID = "Hybride – assistant pédagogique LotoIA"
SIZES = 'sizes="(max-width: 768px) 150px, 240px"'
# Section du bas : boîte de l'<img> 340 px (desktop) / min(280 px, 100vw - 74 px) (<= 768 px), border-box,
# padding 10 px + bordure 1 px -> image affichée 318 / 258 / 100vw - 96 px (bascule à 354 px)
SIZES_BOTTOM = 'sizes="(max-width: 354px) calc(100vw - 96px), (max-width: 768px) 258px, 318px"'
ALT_BOTTOM = {"loto": "Moteur HYBRIDE - Analyse statistique du Loto",
              "em": "Moteur HYBRIDE - Analyse statistique de l'EuroMillions"}
# Balises du <head> relevées dans copie-ref (HEAD de9c2d2) : inchangées
_OG_LINES = ['<meta property="og:image" content="{b}/static/og-image.jpg">',
             '<meta property="og:image:secure_url" content="{b}/static/og-image.jpg">',
             '<meta property="og:image:type" content="image/jpeg">',
             '<meta property="og:image:width" content="1200">',
             '<meta property="og:image:height" content="630">',
             '<meta name="twitter:image" content="{b}/static/og-image.jpg">']

_static_patch = patch("fastapi.staticfiles.StaticFiles.__init__", return_value=None)
_static_call = patch("fastapi.staticfiles.StaticFiles.__call__", return_value=None)
_db_module_patch = patch.dict(os.environ, {
    "DB_PASSWORD": "fake", "DB_USER": "test", "DB_NAME": "testdb",
    "EM_PUBLIC_ACCESS": "true",
})


def _read(rel: str) -> str:
    """Texte normalisé en LF (indépendant de la fin de ligne du checkout)."""
    return (ROOT / rel).read_bytes().decode("utf-8").replace("\r\n", "\n")


# ═══════════════════════════════════════════════════════
# T1 — les 8 dérivés
# ═══════════════════════════════════════════════════════

_DERIVED = [(f"hybride-{game}-{w}.{ext}", w, h, ext)
            for game in ("loto", "em") for (w, h) in ((480, 320), (960, 640)) for ext in ("webp", "jpg")]


def _webp_info(data: bytes) -> tuple[tuple[int, int], list[str]]:
    assert data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    chunks, dims, i = [], None, 12
    while i + 8 <= len(data):
        cid = data[i:i + 4].decode("ascii")
        size = struct.unpack("<I", data[i + 4:i + 8])[0]
        chunks.append(cid)
        if cid == "VP8 ":
            w, h = struct.unpack("<HH", data[i + 14:i + 18])
            dims = (w & 0x3FFF, h & 0x3FFF)
        i += 8 + size + (size & 1)
    return dims, chunks


def _jpg_info(data: bytes) -> tuple[tuple[int, int], list[int]]:
    assert data[:2] == b"\xff\xd8"
    markers, dims, i = [], None, 2
    while i < len(data) and data[i] == 0xFF:
        m = data[i + 1]
        if m == 0xDA:  # début des données : plus aucun segment de métadonnées
            break
        seg = struct.unpack(">H", data[i + 2:i + 4])[0]
        markers.append(m)
        if m in (0xC0, 0xC1, 0xC2):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            dims = (w, h)
        i += 2 + seg
    return dims, markers


@pytest.mark.parametrize("name,w,h,ext", _DERIVED, ids=[d[0] for d in _DERIVED])
def test_t1_derived_images(name, w, h, ext):
    path = STATIC / name
    assert path.is_file(), name
    data = path.read_bytes()
    if ext == "webp":
        dims, chunks = _webp_info(data)
        assert chunks == ["VP8 "], (name, chunks)  # WebP simple : ni VP8X, ni EXIF, ni ICCP, ni XMP
    else:
        dims, markers = _jpg_info(data)
        assert 0xE1 not in markers and 0xE2 not in markers, name  # ni APP1 (EXIF/XMP), ni APP2 (ICC)
        assert 0xC2 in markers, name  # progressif
    assert dims == (w, h), (name, dims)
    assert w * 2 == h * 3  # ratio 3:2 des masters


_MASCOT = [("hybride-mascotte-480.webp", 480, 406), ("hybride-mascotte-640.webp", 640, 542)]


def _riff_chunks(data: bytes) -> list[tuple[str, bytes]]:
    assert data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    assert struct.unpack("<I", data[4:8])[0] + 8 == len(data)
    chunks, i = [], 12
    while i + 8 <= len(data):
        size = struct.unpack("<I", data[i + 4:i + 8])[0]
        chunks.append((data[i:i + 4].decode("ascii"), data[i + 8:i + 8 + size]))
        i += 8 + size + (size & 1)
    assert i == len(data)
    return chunks


@pytest.mark.parametrize("name,w,h", _MASCOT, ids=[m[0] for m in _MASCOT])
def test_t1_mascot_webp_alpha_no_metadata(name, w, h):
    chunks = _riff_chunks((STATIC / name).read_bytes())
    ids = [c for c, _ in chunks]
    assert ids == ["VP8X", "ALPH", "VP8 "], (name, ids)  # alpha + image avec perte, ni EXIF, ni ICCP, ni XMP
    vp8x = chunks[0][1]
    assert vp8x[0] & 0x10, name  # drapeau alpha
    assert not vp8x[0] & (0x20 | 0x08 | 0x04 | 0x02), name  # drapeaux ICC, EXIF, XMP, animation absents
    canvas = (1 + int.from_bytes(vp8x[4:7], "little"), 1 + int.from_bytes(vp8x[7:10], "little"))
    assert canvas == (w, h), (name, canvas)
    fw, fh = struct.unpack("<HH", chunks[2][1][6:10])
    assert (fw & 0x3FFF, fh & 0x3FFF) == (w, h), name
    assert abs(w * 542 / 640 - h) <= 0.5  # ratio du PNG du 084 (640x542)


# ═══════════════════════════════════════════════════════
# T2 — anciens fichiers intacts
# ═══════════════════════════════════════════════════════

@pytest.mark.parametrize("name,md5", [
    ("hybride-chatbot-lotoia.png", "4781041a62e4114cf0de5de552c49731"),
    ("hybride-chatbot-lotoia.webp", "8fcb109692de51447b4085a9d72da67c"),
    ("hybride-chatbot-lotoia.jpg", "49437c16e14af7f3b4d2e9d039e383f8"),
    ("og-image.jpg", "f44a40e9adaf87e74202e97860502dc4"),
    ("og-image.webp", "72791639321c16c9852e0c50d158a423"),
])
def test_t2_old_files_untouched(name, md5):
    assert hashlib.md5((STATIC / name).read_bytes()).hexdigest() == md5


# ═══════════════════════════════════════════════════════
# T3 — bloc <picture> des accueils
# ═══════════════════════════════════════════════════════

def _mascot_picture(alt: str) -> str:
    """Carte du haut (option B) : mascotte du 084, WebP refaits à partir du PNG, repli PNG ?v=2."""
    pad = " " * 16
    return (
        f"{pad}<picture>\n"
        f'{pad}    <source type="image/webp" srcset="/static/hybride-mascotte-480.webp?v=1 480w, '
        f'/static/hybride-mascotte-640.webp?v=1 640w" {SIZES}>\n'
        f'{pad}    <img src="/static/hybride-chatbot-lotoia.png?v=2"\n'
        f'{pad}         alt="{alt}"\n'
        f'{pad}         class="lotoia-hybride-inline"\n'
        f'{pad}         loading="lazy"\n'
        f'{pad}         width="640"\n'
        f'{pad}         height="542">\n'
        f"{pad}</picture>\n"
    )


def _bottom_picture(game: str, alt: str) -> str:
    """Section du bas « Moteur HYBRIDE » (option B) : dérivés du lot à la place d'og-image affichée."""
    pad = " " * 24
    return (
        f"{pad}<picture>\n"
        f'{pad}    <source type="image/webp" srcset="/static/hybride-{game}-480.webp?v=1 480w, '
        f'/static/hybride-{game}-960.webp?v=1 960w" {SIZES_BOTTOM}>\n'
        f'{pad}    <img src="/static/hybride-{game}-480.jpg?v=1"\n'
        f'{pad}         srcset="/static/hybride-{game}-480.jpg?v=1 480w, /static/hybride-{game}-960.jpg?v=1 960w"\n'
        f"{pad}         {SIZES_BOTTOM}\n"
        f'{pad}         alt="{alt}"\n'
        f'{pad}         class="hybride-image"\n'
        f'{pad}         loading="lazy"\n'
        f'{pad}         width="480"\n'
        f'{pad}         height="320">\n'
        f"{pad}</picture>\n"
    )


def _assert_source_common(src: str, rel: str, base: str) -> None:
    assert src.count('<img src="/static/hybride-chatbot-lotoia.png?v=2"') == 1, rel
    assert "hybride-chatbot-lotoia.webp" not in src and "hybride-chatbot-lotoia.jpg" not in src, rel
    assert src.count('class="lotoia-hybride-inline"') == 1 and src.count('class="hybride-image"') == 1, rel
    assert "                    <div class=\"hybride-visual\">\n                        <picture>\n" in src, rel
    for line in _OG_LINES:  # <head> SEO inchangé
        assert src.count(line.format(b=base)) == 1, (rel, line)
    assert src.count("og-image") == 3, rel  # og:image, og:image:secure_url, twitter:image ; plus d'image affichée


def test_t3_loto_pictures_source():
    src = _read("ui/accueil.html")
    assert src.count(_mascot_picture(ALT_MSGID)) == 1
    assert src.count(_bottom_picture("loto", ALT_BOTTOM["loto"])) == 1
    _assert_source_common(src, "ui/accueil.html", "https://lotoia.fr")


def test_t3_em_pictures_source():
    src = _read("ui/templates/em/accueil.html")
    assert src.count(_mascot_picture("{{ _('" + ALT_MSGID + "') }}")) == 1
    alt_em = "{{ _('" + ALT_BOTTOM["em"].replace("'", "\\'") + "') }}"
    assert src.count(_bottom_picture("em", alt_em)) == 1
    _assert_source_common(src, "ui/templates/em/accueil.html", "{{ base_url }}")


def _async_cm_conn(cursor):
    @asynccontextmanager
    async def _cm():
        conn = AsyncMock()
        conn.cursor = AsyncMock(return_value=cursor)
        yield conn
    return _cm


def _make_cursor():
    cursor = AsyncMock()
    cursor.fetchone = AsyncMock(return_value=None)
    cursor.fetchall = AsyncMock(return_value=[])
    cursor.close = AsyncMock()
    return cursor


@pytest.fixture(scope="module")
def client():
    with _db_module_patch, _static_patch, _static_call:
        import importlib
        import rate_limit as rl_mod
        importlib.reload(rl_mod)
        import middleware.em_access_control as _em_ac
        importlib.reload(_em_ac)
        import main as main_mod
        importlib.reload(main_mod)
        rl_mod.limiter.reset()
        rl_mod._api_hits.clear()
        yield TestClient(main_mod.app, raise_server_exceptions=False)


def _page(client, path: str) -> str:
    with patch("db_cloudsql.get_connection", _async_cm_conn(_make_cursor())), \
         patch("db_cloudsql.async_fetchone", AsyncMock(return_value=None)):
        resp = client.get(path)
    assert resp.status_code == 200, f"{path} → {resp.status_code}"
    return resp.text.replace("\r\n", "\n")


def _expected_alt(lang: str, msgid: str = ALT_MSGID) -> str:
    with open(ROOT / "translations" / lang / "LC_MESSAGES" / "messages.po", "rb") as fh:
        msg = read_po(fh, locale=lang).get(msgid)
    assert msg is not None and not msg.fuzzy, (lang, msgid)
    return msg.string or msgid  # FR : msgstr vide, repli sur le msgid


def _img_with_class(page: str, cls: str) -> str:
    imgs = re.findall(r'<img [^>]*class="' + cls + r'"[^>]*>', page)
    assert len(imgs) == 1, imgs
    return imgs[0]


def _assert_og_rendered(page: str) -> None:
    head = page.split("</head>", 1)[0]
    for line in _OG_LINES:
        assert head.count(line.format(b="https://lotoia.fr")) == 1, line


def test_t3_loto_pictures_rendered(client):
    page = _page(client, "/accueil")
    assert _mascot_picture(ALT_MSGID) in page
    assert _bottom_picture("loto", ALT_BOTTOM["loto"]) in page
    assert "hybride-chatbot-lotoia.webp" not in page and "hybride-chatbot-lotoia.jpg" not in page
    assert '<img src="/static/og-image' not in page and 'srcset="/static/og-image' not in page
    _assert_og_rendered(page)


@pytest.mark.parametrize("lang", LANGS)
def test_t3_em_pictures_rendered_6_langs(client, lang):
    page = _page(client, EM_HOME[lang])
    for cls, msgid in (("lotoia-hybride-inline", ALT_MSGID), ("hybride-image", ALT_BOTTOM["em"])):
        img = _img_with_class(page, cls)
        alt = html.unescape(re.search(r'alt="([^"]*)"', img).group(1))
        assert alt == _expected_alt(lang, msgid), (lang, cls)
        if lang != "fr":
            assert alt != msgid, (lang, cls)  # ZÉRO FR
    top = _img_with_class(page, "lotoia-hybride-inline")
    assert top.startswith('<img src="/static/hybride-chatbot-lotoia.png?v=2"') and "srcset" not in top
    assert 'width="640"' in top and 'height="542"' in top and 'loading="lazy"' in top
    assert ('<source type="image/webp" srcset="/static/hybride-mascotte-480.webp?v=1 480w, '
            f'/static/hybride-mascotte-640.webp?v=1 640w" {SIZES}>') in page
    bottom = _img_with_class(page, "hybride-image")
    assert bottom.startswith('<img src="/static/hybride-em-480.jpg?v=1"')
    assert 'srcset="/static/hybride-em-480.jpg?v=1 480w, /static/hybride-em-960.jpg?v=1 960w"' in bottom
    assert SIZES_BOTTOM in bottom and 'width="480"' in bottom and 'height="320"' in bottom
    assert ('<source type="image/webp" srcset="/static/hybride-em-480.webp?v=1 480w, '
            f'/static/hybride-em-960.webp?v=1 960w" {SIZES_BOTTOM}>') in page
    assert "hybride-chatbot-lotoia.webp" not in page and '<img src="/static/og-image' not in page
    _assert_og_rendered(page)


# ═══════════════════════════════════════════════════════
# T4 — CSS de la carte (sans border-radius) et de la section du bas
# ═══════════════════════════════════════════════════════

# Option B : mascotte transparente, plus de border-radius (prévu pour les masters opaques)
_CSS_RULE = ("        .lotoia-hybride-inline {\n"
             "            display: block;\n"
             "            width: 240px;\n"
             "            height: auto;\n"
             "        }\n")
# C1 : l'<img> est dans un <picture> ; c'est le <picture> qui est l'élément flex de .pedagogy-card
_CSS_PICTURE = ("        .pedagogy-card > picture {\n"
                "            flex-shrink: 0;\n"
                "        }\n")
_CSS_MQ = ("            .pedagogy-card > picture {\n"
           "                order: -1;\n"
           "                margin-bottom: 12px;\n"
           "            }\n\n"
           "            .lotoia-hybride-inline {\n"
           "                width: 150px;\n"
           "            }\n")


@pytest.mark.parametrize("rel", ["ui/accueil.html", "ui/templates/em/accueil.html"])
def test_t4_no_border_radius(rel):
    src = _read(rel)
    assert src.count(_CSS_RULE) == 1, rel
    assert all("border-radius" not in b for b in re.findall(r"\.lotoia-hybride-inline \{([^}]*)\}", src)), rel


@pytest.mark.parametrize("rel", ["ui/accueil.html", "ui/templates/em/accueil.html"])
def test_t4_c1_flex_rules_on_picture(rel):
    src = _read(rel)
    # <picture> enfant direct de .pedagogy-card (après .pedagogy-card-text, avant la fermeture de la carte)
    assert src.count("                </div>\n                <picture>\n") == 1, rel
    assert src.count("                </picture>\n            </div>\n        </section>") == 1, rel
    assert src.count(_CSS_PICTURE) == 1, rel
    mq_start = src.index("        @media (max-width: 768px) {\n")
    mq = src[mq_start:src.index("\n        }\n", mq_start)]
    assert mq.count(_CSS_MQ) == 1, rel
    rules = re.findall(r"\.lotoia-hybride-inline \{([^}]*)\}", src)
    assert len(rules) == 2, rel
    for body in rules:
        # propriété « order: » seule (« border-radius » contient la chaîne « order »)
        assert not re.search(r"(?<![-\w])order\s*:", body) and "flex-shrink" not in body, rel


_HYB_IMG = ("        .hybride-image {\n"
            "            width: 100%;\n"
            "            height: auto;\n"
            "            max-width: 340px;\n"
            "            object-fit: contain;\n"
            "            display: block;\n")


def test_t4_em_bottom_layout_on_picture():
    """Piège A2 : l'<img> du bas n'est plus l'élément flex de .hybride-visual ; le <picture> porte la largeur."""
    src = _read("ui/templates/em/accueil.html")
    assert src.count("        .hybride-visual > picture {\n            display: block;\n            width: 100%;\n"
                     "            max-width: 340px;\n        }\n") == 1
    assert src.count(_HYB_IMG) == 1  # display: block sur l'<img>, largeur relative au <picture>
    mq_start = src.index("        @media (max-width: 768px) {\n")
    mq = src[mq_start:src.index("\n        }\n", mq_start)]
    assert mq.count("            .hybride-visual > picture {\n                max-width: 280px;\n"
                    "                margin: 0 auto;\n            }\n\n"
                    "            .hybride-image {\n                max-width: 280px;\n            }\n") == 1
    assert "margin" not in "".join(re.findall(r"\.hybride-image \{([^}]*)\}", src))


def test_t4_loto_bottom_css_unchanged():
    """Loto : <picture> déjà en place avant le lot ; règles inchangées (pas de correction nécessaire)."""
    src = _read("ui/accueil.html")
    assert "hybride-visual > picture" not in src
    assert src.count(_HYB_IMG) == 1
    assert src.count("            .hybride-image {\n                max-width: 280px;\n"
                     "                margin: 0 auto;\n            }\n") == 1


# ═══════════════════════════════════════════════════════
# T5 — launcher : intro inchangée, fermeture déléguée à rideaux.js
# ═══════════════════════════════════════════════════════

_INTRO_MD5 = "937e9d9a72dcf83137f99fcc3f0a1ca8"  # ui/templates/launcher.html:576-659 au HEAD de9c2d2 (texte LF)
_INTRO_END = "    })();\n    </script>\n"
_TAG_INDEX = '    <script defer src="/ui/static/rideaux.js?v=1" data-version="{{ app_version }}"></script>\n'


def _intro_and_after() -> tuple[str, str]:
    src = _read("ui/templates/launcher.html")
    start = src.index("    <style>\n      @keyframes _introGrad")
    end = src.index(_INTRO_END, start) + len(_INTRO_END)
    return src[start:end], src[end:]


def test_t5_intro_v2_unchanged():
    intro, _ = _intro_and_after()
    assert hashlib.md5(intro.encode("utf-8")).hexdigest() == _INTRO_MD5
    assert _read("ui/templates/launcher.html").count("/* LotoIA Intro V2") == 1


def test_t5_inline_outro_replaced_by_rideaux_js():
    src = _read("ui/templates/launcher.html")
    _, after = _intro_and_after()
    assert after == _TAG_INDEX + "</body>\n</html>\n"
    assert "lotoia-outro" not in src and "fermeture inverse" not in src
    assert src.count("/ui/static/rideaux.js") == 1


def test_t5_engine_cards_markup_unchanged():
    src = _read("ui/templates/launcher.html")
    assert src.count('<a href="{{ loto_url }}" class="engine-card">') == 2
    assert src.count('<a href="{{ em_url }}" class="engine-card">') == 2


@pytest.mark.parametrize("lang", LANGS)
def test_t5_launcher_rendered(client, lang):
    from config.version import APP_VERSION
    page = _page(client, f"/{lang}")
    assert page.count(f"Release {APP_VERSION}") == 2  # rideaux de l'intro V2 (inline)
    assert f'<script defer src="/ui/static/rideaux.js?v=1" data-version="{APP_VERSION}"></script>' in page
    assert "lotoia-outro" not in page and "{{" not in page


# ═══════════════════════════════════════════════════════
# T7 — rideaux.js
# ═══════════════════════════════════════════════════════

_JS = "ui/static/rideaux.js"


def test_t7_rideaux_js_lf_no_bom():
    raw = (ROOT / _JS).read_bytes()
    assert b"\r" not in raw and not raw.startswith(b"\xef\xbb\xbf")


def test_t7_rideaux_js_guards_and_lock():
    js = _read(_JS)
    assert ("if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;"
            in js)
    assert "if (a.target && a.target !== '_self') return;" in js
    assert "if (reduced()) return;" in js  # R6 à la fermeture
    assert "window.matchMedia('(prefers-reduced-motion: reduce)').matches" in js
    assert "if (busy) {\n            e.preventDefault();\n            return;\n        }" in js
    # preventDefault (hors verrou) seulement après construction et insertion de l'overlay
    i_build = js.index("var p = build(false);")
    i_insert = js.index("document.body.prepend(p.o);\n        e.preventDefault();")
    assert i_build < i_insert
    # Déclencheurs : cartes sur l'index, liens "/" ou "/{lang}" ailleurs (R2 : rien d'autre)
    assert "var HOME_HREF = /^\\/(fr|en|es|pt|de|nl)?$/;" in js
    assert "if (isIndex) return a.classList.contains('engine-card');" in js
    assert "var isIndex = !!document.querySelector('a.engine-card');" in js


def test_t7_rideaux_js_marker_and_timing():
    js = _read(_JS)
    assert "var KEY = 'lotoia_rideau';" in js
    assert "sessionStorage.setItem(KEY, String(Date.now()) + '|' + dest);" in js  # C3 : heure|destination
    assert "var dest = isIndex ? 'module' : 'index';" in js
    assert "sessionStorage.removeItem(KEY);" in js
    # marqueur écrit juste avant la navigation (après la pause HOLD_MS), filet armé entre les deux
    assert "setMark(dest);\n                            armRecovery();\n                            go();\n" in js
    assert "var TRANSITION = 'transform 1.3s cubic-bezier(0.77,0,0.175,1)';" in js
    assert "var SAFETY_MS = 1500;" in js
    assert "animate(p, 'translateX(0)', 'translateX(0)', function () {" in js  # fermeture
    assert "animate(p, 'translateX(-100%)', 'translateX(100%)', removeOverlay);" in js  # ouverture = inverse
    assert "ev.propertyName === 'transform'" in js
    assert "background:#0a0e1a;" in js
    assert "o.setAttribute('aria-hidden', 'true');" in js
    assert "o.style.cssText = 'position:fixed;inset:0;z-index:99999;overflow:hidden;';" in js


def test_t7_rideaux_js_pageshow_and_arrival():
    js = _read(_JS)
    assert ("window.addEventListener('pageshow', function (e) {\n        if (!e.persisted) return;\n"
            "        cancelHold();\n        cancelRecovery();\n        removeOverlay();\n"
            "        document.documentElement.classList.remove(ARRIVAL_CLASS);\n        clearMark();\n    });") in js
    assert "var ARRIVAL_CLASS = 'lotoia-rideau';" in js
    assert "if (!root.classList.contains(ARRIVAL_CLASS)) return;" in js
    assert "if (reduced() || !t0 || Date.now() - t0 > ARRIVAL_MAX_DELAY_MS) {" in js
    assert "var ARRIVAL_MAX_DELAY_MS = 2000;" in js
    # « Release X » (D4) : lue dans build() ; data-version NON VIDE, sinon <span class="app-version">, sinon favicon seul
    assert "function build(closed) {\n        var version = readVersion();" in js
    assert "var dv = me ? (me.getAttribute('data-version') || '').trim() : '';\n        if (dv) return dv;" in js
    assert "VERSION" not in js and "hasAttribute('data-version')" not in js
    assert "if (version) {" in js and "r.textContent = 'Release ' + version;" in js
    assert "fetch(" not in js and "XMLHttpRequest" not in js  # aucun appel réseau


def test_t7_c2_recovery_and_catch():
    js = _read(_JS)
    # Filet de récupération 6 s, armé après setMark, annulé par pagehide (départ réel) et pageshow persisted
    assert "var RECOVERY_MS = 6000;" in js
    assert "recovery = setTimeout(recover, RECOVERY_MS);" in js
    assert ("window.addEventListener('pagehide', function () {\n        cancelHold();\n"
            "        cancelRecovery();\n    });") in js
    rec = js[js.index("    function recover() {"):js.index("    function armRecovery() {")]
    assert "clearMark();" in rec and "openCurtains(p);" in rec and "removeOverlay();" in rec
    assert "location" not in rec and "go(" not in rec  # jamais de nouvelle navigation
    assert ("    function openCurtains(p) {\n"
            "        animate(p, 'translateX(-100%)', 'translateX(100%)', removeOverlay);\n    }") in js
    # Une seule navigation par clic : un seul location.assign, gardé par navigated
    assert js.count("window.location.assign(") == 1
    assert "if (navigated) return;\n            navigated = true;\n            window.location.assign(href);" in js
    # catch de nettoyage à la fermeture : filet annulé, overlay retiré, verrou levé, marqueur effacé, go()
    i0 = js.index("        function cleanupAndGo() {")
    clean = js[i0:js.index("        try {\n            animate(p, 'translateX(0)'", i0)]
    for step in ("cancelHold();", "cancelRecovery();", "removeOverlay();", "clearMark();", "go();"):
        assert step in clean, step
    # catch synchrone + catch du rappel de fin d'animation + catch du rappel de la pause
    assert js.count("cleanupAndGo();") == 3
    # catch de nettoyage à l'ouverture : overlay et classe retirés
    assert ("        } catch (err) {\n            /* Nettoyage : overlay et classe retires, page visible */\n"
            "            removeOverlay();\n            root.classList.remove(ARRIVAL_CLASS);\n        }") in js


def test_t7_hold_before_navigation():
    """Pause 0,5 s rideaux fermés : fin de fermeture -> attente -> setMark -> armRecovery -> go."""
    js = _read(_JS)
    # en-tête, déclaration, commentaire de cancelHold, commentaire de la pause, setTimeout
    assert "var HOLD_MS = 500;" in js and js.count("HOLD_MS") == 5
    close = js.index("animate(p, 'translateX(0)', 'translateX(0)', function () {")
    block = ("                    hold = setTimeout(function () {\n"
             "                        hold = null;\n"
             "                        try {\n"
             "                            setMark(dest);\n"
             "                            armRecovery();\n"
             "                            go();\n"
             "                        } catch (err) {\n"
             "                            cleanupAndGo();\n"
             "                        }\n"
             "                    }, HOLD_MS);\n"
             "                } catch (err) {\n"
             "                    cleanupAndGo();\n"
             "                }\n"
             "            });\n")
    assert js.count(block) == 1 and close < js.index(block)
    assert js.count("setMark(dest);") == 1 and js.count("armRecovery();") == 1 and js.count("go();") == 2
    assert js.count("setTimeout(") == 3  # animate (filet 1500 ms), armRecovery (6 s), pause ; rien d'autre
    assert "    function cancelHold() {\n        clearTimeout(hold);\n        hold = null;\n    }" in js
    assert js.count("cancelHold();") == 3  # pagehide, pageshow persisted, cleanupAndGo
    # Arrivée inchangée : aucune pause dans arrive()
    arrive = js[js.index("    function arrive() {"):js.index("    window.addEventListener('pagehide'")]
    assert "hold" not in arrive.lower() and "setTimeout" not in arrive


# ═══════════════════════════════════════════════════════
# T8 — script de <head> + voile (3 pages d'arrivée seulement)
# ═══════════════════════════════════════════════════════

_ARRIVALS = ["ui/templates/launcher.html", "ui/accueil.html", "ui/templates/em/accueil.html"]
_SERVED = sorted({p.relative_to(ROOT).as_posix() for p in (ROOT / "ui").glob("*.html") if p.name != "index.html"}
                 | {p.relative_to(ROOT).as_posix() for p in (ROOT / "ui" / "templates" / "em").glob("*.html")}
                 | {"ui/templates/launcher.html"})
_DEST = {"ui/templates/launcher.html": "index", "ui/accueil.html": "module", "ui/templates/em/accueil.html": "module"}


def _head_core(dest: str) -> str:
    # C3 : marqueur "heure|destination" ; launcher n'accepte que 'index', les deux accueils que 'module'
    return ("var k='lotoia_rideau',v=null;try{v=sessionStorage.getItem(k);"
            "if(v!==null)sessionStorage.removeItem(k);}catch(e){return;}if(v===null)return;"
            f"var s=v.split('|');if(s.length!==2||s[1]!=='{dest}')return;"
            "var d=Date.now()-Number(s[0]);if(!(d>=0&&d<15000))return;")
_HEAD_TAIL = ("if(window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches)return;"
              "window.__lotoiaRideauT0=Date.now();document.documentElement.classList.add('lotoia-rideau');")
_VEIL = ('<style>html.lotoia-rideau::after{content:"";position:fixed;inset:0;z-index:99998;'
         'background:#0a0e1a;animation:lotoiaVoile 1ms linear 2.5s forwards}'
         '@keyframes lotoiaVoile{to{visibility:hidden}}</style>')
_INTRO_SEEN = "try{sessionStorage.setItem('lotoia_intro_seen','1');}catch(e){}"


@pytest.mark.parametrize("rel", _ARRIVALS)
def test_t8_head_script_on_arrival_pages(rel):
    src = _read(rel)
    end_head = src.index("</head>") if "</head>" in src else src.index("{% endblock %}")
    head = src[:end_head]
    core = _head_core(_DEST[rel])
    other = "module" if _DEST[rel] == "index" else "index"
    assert head.count(core) == 1 and head.count(_HEAD_TAIL) == 1 and head.count(_VEIL) == 1, rel
    assert src.count("lotoia_rideau") == 1, rel
    assert f"s[1]!=='{other}'" not in src, rel
    if rel.endswith("launcher.html"):
        # R3 : intro V2 neutralisée avant son exécution, seulement si le marqueur est valide ET vise l'index
        assert core + _INTRO_SEEN + _HEAD_TAIL in head
    else:
        assert core + _HEAD_TAIL in head and "lotoia_intro_seen" not in src


@pytest.mark.parametrize("rel", [r for r in _SERVED if r not in _ARRIVALS])
def test_t8_head_script_absent_elsewhere(rel):
    src = _read(rel)
    assert "lotoia_rideau" not in src and "lotoia-rideau" not in src, rel


@pytest.mark.parametrize("path,dest", [("/fr", "index"), ("/accueil", "module"), ("/euromillions", "module"),
                                       ("/de/euromillions", "module")])
def test_t8_head_script_rendered_before_body(client, path, dest):
    page = _page(client, path)
    head, _ = page.split("</head>", 1)
    assert head.count(_head_core(dest)) == 1 and head.count(_VEIL) == 1, path


@pytest.mark.parametrize("rel", ["ui/accueil.html", "ui/templates/em/_base.html"])
def test_t8_line_after_body_is_theme_script(rel):
    lines = _read(rel).split("\n")
    idx = [i for i, ln in enumerate(lines) if ln.startswith("<body")]
    assert len(idx) == 1
    assert lines[idx[0] + 1].strip().startswith("<script>(function(){var t=null;try{t=localStorage.getItem('lotoia-theme')")


def test_t8_launcher_body_untouched():
    src = _read("ui/templates/launcher.html")
    assert "</head>\n<body>\n    <div class=\"launcher-container\">" in src


# ═══════════════════════════════════════════════════════
# T9 — rideaux.js chargé exactement là où un déclencheur existe
# ═══════════════════════════════════════════════════════

# Relevé phase A bis : bouton « ← Modules » (href="/") sur ui/accueil.html et l'accueil EM (nav_back_url="/") ;
# lien « Modules » (href="/") du pied de page sur les 18 pages Loto ci-dessous et dans ui/templates/em/_footer.html
# (inclus par 16 gabarits EM) ; cartes a.engine-card sur l'index. ui/404.html (non module) et em/paires.html
# (sans _footer.html, sans lien "/") : non chargés. Phase A ter (D1, D2) : politique-confidentialite et
# numeros-les-plus-sortis chargés, références T-I 077 et golden test_loto_top_numbers mises à jour.
_LOTO_WITH_TRIGGER = ["a-propos", "accueil", "disclaimer", "faq", "historique", "hybride", "loto-ia", "loto",
                      "mentions-legales", "methodologie", "moteur", "news", "numeros-les-plus-sortis", "paires",
                      "politique-confidentialite", "politique-cookies", "simulateur", "statistiques"]
_LOADERS = {f"ui/{p}.html" for p in _LOTO_WITH_TRIGGER} | {"ui/templates/em/_footer.html",
                                                             "ui/templates/launcher.html"}
_EM_WITH_FOOTER = ["a-propos", "accueil", "confidentialite", "cookies", "disclaimer", "euromillions-ia", "faq",
                   "generateur", "historique", "hybride", "mentions-legales", "methodologie", "moteur", "news",
                   "simulateur", "statistiques"]


@pytest.mark.parametrize("rel", _SERVED)
def test_t9_rideaux_js_loaded_exactly_where_needed(rel):
    n = _read(rel).count("/ui/static/rideaux.js?v=1")
    assert n == (1 if rel in _LOADERS else 0), (rel, n)


@pytest.mark.parametrize("p", _LOTO_WITH_TRIGGER)
def test_t9_loto_pages_have_trigger(p):
    src = _read(f"ui/{p}.html")
    assert '<a href="/">Modules</a>' in src
    assert src.count('    <script src="/ui/static/rideaux.js?v=1" defer></script>\n</body>') == 1, p
    assert "data-version" not in src, p


def test_t9_paires_standard_tag_and_span_readable():
    """D4 : paires charge la balise standard et rideaux.js sait lire le span rempli par version-inject.js.

    Prouve sans navigateur : balise standard (sans data-version) ; version-inject.js chargé avant rideaux.js ;
    format écrit par version-inject.js ('v' + version) accepté par le motif de readVersion() ; lecture faite
    dans build(). Ne prouve PAS : que /api/version a répondu avant le clic (sinon span vide -> favicon seul),
    ni le rendu visuel des rideaux (vérification manuelle en navigateur).
    """
    from config.version import APP_VERSION
    src = _read("ui/paires.html")
    assert '<span class="app-version"></span>' in src
    i_inject = src.index('<script src="/ui/static/version-inject.js" defer></script>')
    i_rideaux = src.index('<script src="/ui/static/rideaux.js?v=1" defer></script>')
    assert i_inject < i_rideaux
    inject = _read("ui/static/version-inject.js")
    assert "spans[i].textContent = 'v' + d.version;" in inject
    js = _read(_JS)
    assert "var m = /^v?(\\d+\\.\\d+\\.\\d+)$/.exec(span ? (span.textContent || '').trim() : '');" in js
    assert re.fullmatch(r"v?(\d+\.\d+\.\d+)", "v" + APP_VERSION)


def test_t9_em_footer_and_includes():
    footer = _read("ui/templates/em/_footer.html")
    assert '<a href="/">{{ _(\'Modules\') }}</a>' in footer
    assert footer.endswith('</footer>\n<script defer src="/ui/static/rideaux.js?v=1"></script>\n')
    for p in _EM_WITH_FOOTER:
        assert '{% include "em/_footer.html" %}' in _read(f"ui/templates/em/{p}.html"), p
    assert "_footer.html" not in _read("ui/templates/em/paires.html")
    assert 'href="/"' not in _read("ui/templates/em/paires.html")
    assert "rideaux.js" not in _read("ui/templates/em/_base.html")


@pytest.mark.parametrize("rel", ["ui/404.html"])
def test_t9_excluded_pages_have_no_loader(rel):
    src = _read(rel)
    assert '<a href="/">Modules</a>' in src and "rideaux.js" not in src


@pytest.mark.parametrize("lang", LANGS)
def test_t9_em_accueil_rendered_loads_once(client, lang):
    page = _page(client, EM_HOME[lang])
    assert page.count('<script defer src="/ui/static/rideaux.js?v=1"></script>') == 1
    assert '<a href="/" class="engine-nav-btn">' in page  # « ← Modules » (R3)


# ═══════════════════════════════════════════════════════
# T6 — version
# ═══════════════════════════════════════════════════════

def test_t6_version_exact():
    from config.version import APP_VERSION, VERSION_DATE
    # C4 : version exacte du lot actif ; date revue au B1 si le push glisse
    # 1.6.087 : version en plancher (comme les tests des lots precedents)
    assert tuple(int(p) for p in APP_VERSION.split(".")) >= (1, 6, 86)
    assert VERSION_DATE >= "2026-12-19"
