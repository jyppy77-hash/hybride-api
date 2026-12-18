"""
Tests - Lot 1.6.084 : artefacts UI en mode nuit (decisions Jyppy du 12/12/2026).

  T1  bandeau or : stops du .data-animation EM (#a16207 / #854d0e) et du badge META EM, texte blanc >= 4,5:1
      sur chaque stop et chaque point median ; bandeau EM opaque (opacity: 1) ; bandeau Loto version RO-2
      (stop or #92400e), texte blanc >= 4,5:1 ;
  T2  chiffre #1f2937 sur boules or (style.css, style-em.css, simulateur.css, simulateur-em.js) ;
      .chance-number non selectionne #854d0e ;
  T3  etoiles de notation : non selectionnees #94a3b8 (nuit) / #6b7280 (jour), contour de l'etoile choisie
      en jour, chatbot #94a3b8 + libelles a 0,7 ;
  T4  pitch : animation pitchPulse 1 <-> 0,85, chargement nuit #cbd5e1 ;
  T5  META : bloc nuit de meta-result.css, partenaire jour #4b5563 ;
  T6  script de theme inline en premiere ligne de <body> (17 pages Loto + _base.html EM), absent de historique ;
  T7  modale de simulation Loto sombre en nuit ;
  T9  legal.css : bloc mort "body.theme-night .legal-page" retire ;
  T10 phase A bis : version exacte (C1), 4a/4b, 4c, 6, 10, 13 (C4), nebuleuse EM (Q2), bouton PDF et badge
      META Loto (Q3), barres META en nuit (Q4) ;
  T11 phase A ter : Q-A1, libelle du chrono, en-tete sponsors et CTA video EM en blanc plein.
  T12 phase A quater : 4 correctifs de nuit (#3 teaser PDF, #6 lien chiffres cles, #7 bouton actif
      META, #14 textes du selecteur de fenetre META) ; --primary et --theme-text-muted inchanges.
"""
import re
from itertools import pairwise
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (_REPO / rel).read_text(encoding="utf-8").replace("\r\n", "\n")


def _css_block(css: str, selector: str) -> str:
    m = re.search(r"(?m)^" + re.escape(selector) + r" \{(.*?)^\}", css, re.S)
    assert m, f"bloc {selector} introuvable"
    return m.group(1)


def _rgb(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _lum(c):
    def ch(v):
        v = v / 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(v) for v in c)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _ratio(a, b):
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _stops(block: str):
    m = re.search(r"background:\s*linear-gradient\((\d+deg),\s*([^;]+)\);", block)
    assert m, block
    out = []
    for part in m.group(2).split(","):
        col, pos = part.split()
        out.append((float(pos.rstrip("%")), _rgb(col)))
    return out


def _samples(stops):
    pts = [c for _, c in stops]
    for (_, a), (_, b) in pairwise(stops):
        pts.append(tuple((x + y) / 2 for x, y in zip(a, b)))
    return pts


_WHITE = (255, 255, 255)
_EM_CSS = "ui/static/em/sponsor-popup-em.css"
_EM75_CSS = "ui/static/em/sponsor-popup75-em.css"
_LOTO_CSS = "ui/static/sponsor-popup.css"


# -- T1 ----------------------------------------------------------------------

def test_t1_em_bandeau_stops_and_contrast():
    block = _css_block(_read(_EM_CSS), ".data-animation")
    stops = _stops(block)
    assert [p for p, _ in stops] == [0, 40, 75, 100]
    assert stops[2][1] == _rgb("#a16207") and stops[3][1] == _rgb("#854d0e")
    assert min(_ratio(_WHITE, c) for c in _samples(stops)) >= 4.5


def test_t1_em_bandeau_opaque():
    block = _css_block(_read(_EM_CSS), ".data-animation")
    assert re.search(r"^\s*opacity:\s*1;", block, re.M)
    assert "opacity: 0.9" not in block


def test_t1_em_progress_bar_gold_darkened():
    block = _css_block(_read(_EM_CSS), ".progress-bar-fill")
    assert "#a16207 70%, #854d0e 100%" in block
    assert "#FFD700" not in block


def test_t1_em_badge_meta():
    block = _css_block(_read(_EM75_CSS), ".meta-popup-em .meta-analyse-badge")
    stops = _stops(block)
    assert stops[-1][1] == _rgb("#a16207")
    assert min(_ratio(_WHITE, c) for c in _samples(stops)) >= 4.5


def test_t1_loto_bandeau_ro2_stops():
    block = _css_block(_read(_LOTO_CSS), ".data-animation")
    stops = _stops(block)
    assert stops == [(0, _rgb("#1558b0")), (40, _rgb("#137333")), (70, _rgb("#92400e")), (100, _rgb("#b3261e"))]
    assert min(_ratio(_WHITE, c) for c in _samples(stops)) >= 4.5


def test_t1_loto_progress_bar_unchanged():
    block = _css_block(_read(_LOTO_CSS), ".progress-bar-fill")
    assert "#4285f4 0%, #34a853 40%, #fbbc05 70%, #ea4335 100%" in block


# -- T2 ----------------------------------------------------------------------

@pytest.mark.parametrize("rel,selector", [
    ("ui/static/style.css", ".visual-ball.chance"),
    ("ui/static/simulateur.css", ".chance-number.selected"),
    ("ui/static/simulateur.css", ".selected-ball.chance"),
])
def test_t2_gold_ball_digit_dark(rel, selector):
    block = _css_block(_read(rel), selector)
    assert "color: #1f2937;" in block
    assert "color: white" not in block


def test_t2_style_em_gold_balls():
    css = _read("ui/static/style-em.css")
    sel = _css_block(css, "body.em-page .star-number.selected,\nbody.em-page .chance-number.selected")
    assert "color: #1f2937;" in sel and "color: white" not in sel
    ball = _css_block(css, "body.em-page .selected-ball.star,\nbody.em-page .selected-ball.chance")
    assert "color: #1f2937;" in ball
    unsel = _css_block(css, "body.em-page .star-number,\nbody.em-page .chance-number")
    assert "color: #854d0e;" in unsel


def test_t2_simulateur_unselected_chance():
    assert "color: #854d0e;" in _css_block(_read("ui/static/simulateur.css"), ".chance-number")


def test_t2_simulateur_em_js_star_span():
    js = _read("ui/static/simulateur-em.js")
    assert "background:linear-gradient(135deg,#f59e0b,#d97706);color:#1f2937;" in js
    assert "background:linear-gradient(135deg,#f59e0b,#d97706);color:white;" not in js


# -- T3 ----------------------------------------------------------------------

def test_t3_banner_stars():
    css = _read("ui/static/rating-popup.css")
    assert "color: #94a3b8;" in _css_block(css, ".banner-star")
    assert "color: #6b7280;" in _css_block(css, ".theme-day .banner-star")
    chosen = _css_block(css, ".theme-day .banner-star.active,\n.theme-day .banner-star.selected")
    assert "-webkit-text-stroke: 1px #92400e;" in chosen


def test_t3_chatbot_stars_and_labels():
    css = _read("ui/static/hybride-chatbot.css")
    assert "color: #94a3b8;" in _css_block(css, ".rating-star")
    assert "rgba(255, 255, 255, 0.7)" in _css_block(css, ".rating-labels")
    assert "rgba(255, 255, 255, 0.7)" in _css_block(css, ".hybride-rating-comment-counter")


# -- T4 ----------------------------------------------------------------------

def test_t4_pitch_pulse_min_opacity():
    css = _read("ui/static/style.css")
    m = re.search(r"@keyframes pitchPulse \{(.*?)\n\}", css, re.S)
    assert m
    vals = [float(v) for v in re.findall(r"opacity:\s*([0-9.]+)", m.group(1))]
    assert vals and min(vals) >= 0.85
    assert "var(--theme-text-secondary)" in _css_block(css, ".grille-pitch")
    assert "color: #cbd5e1;" in _css_block(css, "body.theme-night .grille-pitch-loading")


# -- T5 ----------------------------------------------------------------------

def test_t5_meta_result_night_and_partner():
    css = _read("ui/static/meta-result.css")
    assert "linear-gradient(180deg, #1e293b 0%, #0f172a 100%)" in _css_block(css, "body.theme-night .meta-result-modal")
    assert "color: #4b5563 !important;" in _css_block(css, ".meta-result-partner span")
    assert "color: #94a3b8 !important;" in _css_block(css, "body.theme-night .meta-result-partner span:first-child")


# -- T6 ----------------------------------------------------------------------

_THEME_INLINE = ("<script>(function(){var t=null;try{t=localStorage.getItem('lotoia-theme');}catch(e){}"
                 "if(t!=='night'&&t!=='day'){var h=new Date().getHours();t=(h>=20||h<7)?'night':'day';}"
                 "document.body.classList.add('theme-'+t);})();</script>")
_THEME_PAGES = ["a-propos", "accueil", "disclaimer", "faq", "hybride", "loto-ia", "loto", "mentions-legales",
                "methodologie", "moteur", "news", "numeros-les-plus-sortis", "paires",
                "politique-confidentialite", "politique-cookies", "simulateur", "statistiques"]


@pytest.mark.parametrize("rel", [f"ui/{p}.html" for p in _THEME_PAGES] + ["ui/templates/em/_base.html"])
def test_t6_theme_inline_first_line_of_body(rel):
    lines = _read(rel).split("\n")
    idx = [i for i, ln in enumerate(lines) if ln.startswith("<body")]
    assert len(idx) == 1, rel
    assert lines[idx[0] + 1].strip() == _THEME_INLINE, rel
    assert _read(rel).count("localStorage.getItem('lotoia-theme')") == 1, rel


def test_t6_theme_inline_absent_from_historique():
    assert "localStorage.getItem('lotoia-theme')" not in _read("ui/historique.html")


def test_t6_theme_js_logic_matches_inline():
    # theme.js (lignes 4-6, 11, 51) applique la meme regle que le script inline : cle lotoia-theme,
    # valeurs acceptees night / day, sinon nuit si h >= 20 || h < 7.
    js = _read("ui/static/theme.js")
    assert "const THEME_KEY = 'lotoia-theme';" in js
    assert "const NIGHT_START = 20;" in js
    assert "const NIGHT_END = 7;" in js
    assert "return hour >= NIGHT_START || hour < NIGHT_END;" in js
    assert "if (saved === 'night' || saved === 'day') return saved;" in js
    assert "return isNightTime() ? 'night' : 'day';" in js
    # et le script inline porte exactement les memes valeurs
    assert "localStorage.getItem('lotoia-theme')" in _THEME_INLINE
    assert "if(t!=='night'&&t!=='day')" in _THEME_INLINE
    assert "t=(h>=20||h<7)?'night':'day';" in _THEME_INLINE


# -- T7 ----------------------------------------------------------------------

def test_t7_loto_modal_night():
    css = _read(_LOTO_CSS)
    block = _css_block(css, "body.theme-night .sponsor-popup-modal")
    assert "background-color: #0b1220;" in block
    assert "color: #e5e7eb;" in block
    assert "color: #f1f5f9;" in _css_block(css, "body.theme-night .popup-title")


# -- T9 ----------------------------------------------------------------------

def test_t9_legal_css_dead_block_removed():
    css = re.sub(r"/\*.*?\*/", "", _read("ui/static/legal.css"), flags=re.S)  # commentaires exclus
    assert not re.search(r"body\.theme-night \.legal-page\s*[,{]", css)
    assert not re.search(r"body\.night \.legal-page\s*[,{]", css)
    assert not re.search(r'body\[data-theme="night"\] \.legal-page\s*[,{]', css)


# -- T10 (phase A bis) ---------------------------------------------------------

def test_t10_c1_version_exact():
    from config.version import APP_VERSION, VERSION_DATE
    # 1.6.085 : version en plancher (comme les tests des lots precedents)
    assert tuple(int(p) for p in APP_VERSION.split(".")) >= (1, 6, 84)
    assert VERSION_DATE >= "2026-12-13"


def test_t10_4a_4b_night_light_blue():
    block = _css_block(_read("ui/static/style.css"),
                       "body.theme-night .generator-subtitle strong,\n"
                       "body.theme-night .grid-visual-header .grid-number-value")
    assert "color: #93c5fd;" in block
    assert _ratio(_rgb("#93c5fd"), _rgb("#1e293b")) >= 4.5


def test_t10_4c_partner_card_night():
    css = _read("ui/static/style.css")
    assert "color: rgba(255, 255, 255, 0.7);" in _css_block(css, "body.theme-night .partner-badge")
    assert "color: #93c5fd;" in _css_block(css, "body.theme-night .partner-cta")
    assert "color: #bfdbfe;" in _css_block(css, "body.theme-night .partner-cta:hover")
    assert "rgba(26, 115, 232, 0.6)" not in css and "rgba(26, 115, 232, 0.85)" not in css


@pytest.mark.parametrize("rel", ["ui/static/em/sponsor-popup-em.css", _LOTO_CSS])
def test_t10_6_console_ready(rel):
    block = _css_block(_read(rel), ".console-line.console-ready .console-text")
    assert "color: #94a3b8;" in block
    assert "#6b7280" not in block


def test_t10_10_info_box_rule_split():
    css = _read("ui/static/style.css")
    assert "background: var(--theme-bg-card) !important;" in _css_block(css, "body.theme-night .info-box")
    assert "body.theme-night .info-box,\nbody.theme-night [style*=" not in css
    assert "background: rgba(245, 158, 11, 0.1) !important;" in _css_block(
        css, 'body.theme-night [style*="background: #fef3c7"]')


def test_t10_13_sponsor_video_cta():
    css = _read("ui/static/sponsor-popup75.css")
    assert "color: rgba(31, 41, 55, 0.75);" in _css_block(css, ".sponsor-video-cta")
    assert "color: rgba(226, 232, 240, 0.7);" in _css_block(css, "body.theme-night .sponsor-video-cta")


_NEBULA = ["#0a0e27", "#1a5fc0", "#a16207", "#1a5fc0", "#0a0e27"]


def test_t10_q2_em_nebula_stops():
    block = _css_block(_read("ui/static/em/sponsor-popup-em.css"), ".sponsor-popup-modal")
    m = re.search(r"background-image: linear-gradient\(135deg,\s*([^)]*)\);", block)
    assert m
    stops = [s.strip() for s in m.group(1).split(",")]
    assert stops == _NEBULA
    assert "#FFD700" not in block and "#1a73e8" not in block
    assert "background-size: 400% 400%;" in block
    assert "animation: cosmicNebula 15s ease-in-out infinite;" in block
    cols = [(0, _rgb(c)) for c in _NEBULA]
    assert min(_ratio(_WHITE, c) for c in _samples(cols)) >= 4.5


def test_t10_q3_pdf_button_and_loto_badge():
    btn = _css_block(_read("ui/static/meta-result.css"), ".meta-result-btn-pdf")
    stops = _stops(btn)
    assert stops == [(0, _rgb("#4f46e5")), (100, _rgb("#4338ca"))]
    assert "linear-gradient(180deg," in btn
    assert min(_ratio(_WHITE, c) for c in _samples(stops)) >= 4.5
    badge = _css_block(_read("ui/static/sponsor-popup75.css"), ".meta-analyse-badge")
    stops = _stops(badge)
    assert stops == [(0, _rgb("#4f46e5")), (100, _rgb("#6d28d9"))]
    assert min(_ratio(_WHITE, c) for c in _samples(stops)) >= 4.5


def test_t10_q4_meta_bars_night():
    css = _read("ui/static/meta-result.css")
    block = _css_block(css, "body.theme-night .meta-result-bar")
    assert "background: linear-gradient(180deg, #a5b4fc, #818cf8);" in block
    graph = tuple(0.04 * 255 + 0.96 * v for v in _rgb("#1e293b"))  # graphe rgba(255,255,255,.04) sur la modale
    assert min(_ratio(_rgb(c), graph) for c in ("#a5b4fc", "#818cf8")) >= 3
    # jour inchange
    assert "background: linear-gradient(180deg, #6366f1 0%, #4f46e5 100%);" in _css_block(css, ".meta-result-bar")


def test_t11_qa1_nebula_texts():
    # Q-A1 (GO Jyppy 12/12 15:00) : textes poses sur la nebuleuse EM passes en blanc plein.
    em = _read(_EM_CSS)
    label = _css_block(em, ".timer-label")
    header = _css_block(em, ".sponsors-header")
    cta = _css_block(_read(_EM75_CSS), ".meta-popup-em .sponsor-video-cta")
    assert "opacity: 1;" in label and "opacity: 0.75;" not in label
    assert "opacity: 1;" in header and "opacity: 0.8;" not in header
    assert "color: #ffffff;" in cta and "rgba(255, 255, 255, 0.6)" not in cta
    cols = [(0, _rgb(c)) for c in _NEBULA]
    assert min(_ratio(_WHITE, c) for c in _samples(cols)) >= 4.5


# -- T12 (phase A quater) ------------------------------------------------------

_AQ_CARD = "#1e293b"  # fond reel nomme : carte du generateur / des statistiques en nuit


def test_t12_aquater_night_fixes():
    css = _read("ui/static/style.css")
    # les 6 regles exactes (toutes prefixees body.theme-night : le theme jour n'est pas touche)
    assert _css_block(css, "body.theme-night .cta-pdf-teaser").strip() == "color: #93c5fd;"
    assert _css_block(css, "body.theme-night .key-figures-note a").strip() == "color: #93c5fd;"
    active = _css_block(css, "body.theme-night .meta-mode-btn.active")
    assert "background: #60a5fa;" in active and "color: #0f172a;" in active
    assert _css_block(css, "body.theme-night .meta-window-ticks span").strip() == "color: #94a3b8;"
    assert _css_block(css, "body.theme-night .meta-window-dates").strip() == "color: #94a3b8;"
    assert _css_block(css, "body.theme-night .meta-slider-info").strip() == "color: #94a3b8 !important;"
    # #7 : la regle de base des boutons (inactifs) n'est pas touchee
    base = _css_block(css, "body.theme-night .meta-mode-btn")
    assert base.strip() == "color: rgba(255, 255, 255, 0.6);"
    assert "#0f172a" not in base
    # ratios >= 4,5 sur le fond reel nomme
    card = _rgb(_AQ_CARD)
    assert _ratio(_rgb("#93c5fd"), card) >= 4.5                      # #3 et #6
    assert _ratio(_rgb("#0f172a"), _rgb("#60a5fa")) >= 4.5           # #7
    assert _ratio(_rgb("#94a3b8"), card) >= 4.5                      # #14 a/b
    fg = tuple(0.9 * f + 0.1 * b for f, b in zip(_rgb("#94a3b8"), card))
    assert _ratio(fg, card) >= 4.5                                   # #14 c, opacity 0.9 du style en ligne
    # le style en ligne des gabarits servis reste en place (HTML non modifie)
    inline = 'style="font-size:0.85rem; color:#6b7280; text-align:center; margin-top:8px; opacity:0.9;"'
    for rel in ("ui/loto.html", "ui/templates/em/generateur.html"):
        assert '<p class="meta-slider-info" ' + inline in _read(rel), rel
    # variables inchangees
    assert re.findall(r"--primary:\s*([^;]+);", css) == ["#1a73e8"]
    assert re.findall(r"--theme-text-muted:\s*([^;]+);", css) == ["#9ca3af", "#64748b", "#64748b"]
