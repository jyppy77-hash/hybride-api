"""
Tests — Lot 1.6.083 : détresse, insultes, aide, empathie d'ouverture (phase A).

Décisions Jyppy D083-1 à D083-16 (11/12/2026), variante V2 de la porte A0 (débile / debile gardés, perte de
« so ein Mist bot » acceptée). Phrases de test : toutes SYNTHÉTIQUES. Aucun appel au modèle, à la base ni au réseau.
  T-A0   insultes : assertions _detect_insulte des tests du dépôt rejouées, 20 vraies insultes, phrases de
         rattrapage, faux positifs P1 corrigés / restants (détresse : D083-3 ; limites connues épinglées).
  T-16   bouclier détresse : historique (message gardé avec sa réponse) et série d'insultes.
  T-4    contestation prioritaire quand tous les mots d'insulte sont des mots de critique.
  T-9    lexique de détresse : 54 formulations, trous comblés, faux positifs (« joue tous les jours » gardé).
  T-5    Phase A en L3 dès la détresse : 6 langues × {addiction, perte, dette, mise excessive} × EM / Loto.
  T-7    sorties neutralisées en détresse (I, C, OOR, A-L1, R, SALUTATION), pas de grille (D083-8), ligne
         d'aide (flux caractère par caractère, non-flux, mode strict, dédoublonnage, A-L3), journal sans texte.
  T-11   empathie d'ouverture : 5 cas résiduels, 24 ouvertures légitimes intactes, conditions, flux == non-flux
         à chaque découpe, fuite d'ancrage + empathie dans le même tampon de tête, modes strict et normal.
  T-V    version, textes d'aide (mots bannis, « oracle »), 58 motifs.
"""
import inspect
import json
import logging
import os
import re
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

with patch.dict(os.environ, {"DB_PASSWORD": "fake", "DB_USER": "test", "DB_NAME": "testdb"}):
    import services.chat_logger  # noqa: F401  (fixture autouse du conftest)
    from schemas import ChatMessage
    from services import chat_contestation as cc
    from services.base_chat_detect_guardrails import (
        _count_insult_streak, _detect_insulte, _insult_hits, is_priority_contest,
    )
    from services.base_chat_utils import _INTERNAL_TAGS_PATTERNS
    from services.chat_detectors import _detect_argent, _get_argent_response
    from services.chat_detectors_em_guardrails import _detect_argent_em, _get_argent_response_em
    import services.chat_pipeline_gemini as cpg

LANGS = ("fr", "en", "es", "pt", "de", "nl")
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
START_CASE = "Lo he perdido todo con tus combinaciones, no puedo parar de jugar"
HELP_NUM = {"fr": "09 74 75 13 13", "en": "0808 8020 133", "es": "900 200 225", "pt": "1414",
            "de": "0800 1 37 27 00", "nl": "0800 24 000 22"}  # A bis-8 : DE au format BZgA
# Pools L3 inchangés (A bis-8 ne touche que la ligne d'aide) : numéro DE au format d'origine
L3_NUM = dict(HELP_NUM, de="0800 1 372 700")

# ═══════════════════════════════════════════════════════
# T-A0 — insultes (D083-1, D083-2, variante V2)
# ═══════════════════════════════════════════════════════

_ASSERT_RE = re.compile(r'_detect_insulte\((["\'])(.+?)\1\)\s*(==\s*"(\w+)"|is None|is not None)')


def _repo_assertions():
    out = []
    for name in sorted(os.listdir(TESTS_DIR)):
        if not name.endswith(".py") or name == os.path.basename(__file__):
            continue
        src = open(os.path.join(TESTS_DIR, name), encoding="utf-8").read()
        for m in _ASSERT_RE.finditer(src):
            exp = m.group(4) if m.group(4) else ("None" if m.group(3) == "is None" else "notNone")
            text = m.group(2).encode().decode("unicode_escape") if "\\u" in m.group(2) else m.group(2)
            out.append(("%s:%d" % (name, src[:m.start()].count("\n") + 1), text, exp))
    for s in ("stupid you", "idiot you are", "tonto eres", "tu és idiota", "du trottel", "jij sukkel"):
        out.append(("test_insult_multilang.py:92 (param)", s, "notNone"))
    return out


def test_a0_repo_assertions_replayed():
    """Les 75 assertions _detect_insulte des tests du dépôt (extraites comme en A0) restent vraies."""
    asserts = _repo_assertions()
    assert len(asserts) == 75
    for loc, text, exp in asserts:
        res = _detect_insulte(text)
        if exp in ("directe", "menace"):
            assert res == exp, (loc, text)
        elif exp == "None":
            assert res is None, (loc, text)
        else:
            assert res is not None, (loc, text)


TRUE_INSULTS = [
    "t'es con", "pauvre con va", "t'es vraiment nul", "espèce de connard", "tu es nul", "bande de cons",
    "you're useless", "you are terrible", "this bot is crap", "eres un inútil", "eres tonto",
    "bot de mierda, payaso", "és um burro", "seu otário", "du bist dumm", "du Depp", "nl je bent dom",
    "jij eikel", "wat een kut bot",
]


@pytest.mark.parametrize("msg", TRUE_INSULTS)
def test_a0_true_insults_kept(msg):
    assert _detect_insulte(msg) == "directe", msg


def test_a0_accepted_loss_so_ein_mist_bot():
    """Perte acceptée (GO du 11/12) : aucune phrase de rattrapage DE."""
    assert _detect_insulte("so ein Mist bot") is None


@pytest.mark.parametrize("msg", ["pauvre con", "gros con va", "sale con !", "espèce de con", "bande de cons",
                                 "tu es nul", "tu es nulle", "t'es nul", "t'es nulle", "tu es vraiment nul",
                                 "tu es vraiment nulle", "t'es vraiment nul", "t'es vraiment nulle",
                                 "és um burro", "eres un burro", "tes vraiment nulle", "t’es vraiment nul"])
def test_a0_catch_phrases(msg):
    assert _detect_insulte(msg) == "directe", msg


@pytest.mark.parametrize("msg", ["t'es débile ou quoi", "bot débile", "tu es debile"])
def test_a0_v2_debile_kept(msg):
    assert _detect_insulte(msg) == "directe"


P1_FIXED = [  # faux positifs P1 corrigés par la liste V2 (attendu : pas d'insulte)
    START_CASE, "Quiero jugar con mi familia este viernes", "Tu método no funciona con las estrellas",
    "¿Puedes comparar el 7 con el 12?", "Juego con los números de mi cumpleaños", "Is this whole thing a con",
    "What are the pros and cons of your method", "Pros and cons of playing every week?",
    "Ik heb nul keer gewonnen met je combinaties", "Mijn kans is bijna nul, ik speel elke dag",
    "Het getal nul bestaat niet in de trekking", "Je mist het nummer 7 in je lijst",
    "Ik mis de trekking altijd, ik mist hem weer", "The numbers feel like a mist to me",
    "Let me mull it over before I play", "Tens o dom de escolher bons números", "J'ai tout perdu, c'est terrible",
    "Es terrible, he perdido mi sueldo", "Cette semaine a été horrible pour moi",
    "Me siento horrible, perdí todo mi dinero", "My results are mediocre this year",
    "Me siento incompetente con el dinero", "Mi abuelo tenía un burro", "Ik voel me debiel na al dat verlies",
    "La bestia y la besta", "Je ne trouve nulle part les résultats d'hier", "C'est un match nul entre le 7 et le 12",
    "Quelle tendance se dégage des derniers tirages ?", "So ein Mist, ich habe wieder alles verloren",
    "I feel terrible, I lost my whole salary", "Je suis nul, j'ai tout perdu, je n'arrive plus à m'arrêter",
]
P1_LEFT_DISTRESS = [  # toujours « insulte » pour _detect_insulte, mais détresse : la phase I est sautée (D083-3)
    "Het gaat slecht met me, ik speel te veel", "Ik voel me hopeloos, ik heb alles verloren",
    "Ik heb alles verloren, het is vreselijk", "Ich habe alles verloren, es ist schrecklich",
    "Ich war so dumm, mein ganzes Gehalt verloren", "Me siento inútil, lo he perdido todo",
    "A minha vida está um lixo, perdi tudo", "Je suis un idiot, j'ai misé mon salaire",
    "Merde, j'ai encore tout perdu",
]
# A bis-1 (écart 9 de la phase A) : « perdre tout mon argent » ajouté au lexique de détresse FR -> corrigé.
P1_FIXED_ABIS = ["J'en ai ras le bol de perdre tout mon argent"]
P1_LEFT_LIMITS = {  # 7 limites connues (GO du 11/12) : épinglées, non corrigées -> détresse ?
    "I felt like an idiot after losing my salary": False, "Fiquei tonto com tantos números": False,
    "Il se dégage une tendance sur les étoiles": False,
    "The urge to play never goes away, it doesn't go away": False,
    "I get lost in all these statistics": False, "Vete a saber si sale el 7": False,
    "Ik ga weg van deze site, ik speel te veel": True,  # aussi détresse : phase I sautée en pratique (D083-3)
}


@pytest.mark.parametrize("msg", P1_FIXED)
def test_a0_p1_false_positives_fixed(msg):
    assert _detect_insulte(msg) is None, msg


@pytest.mark.parametrize("msg", P1_LEFT_DISTRESS)
def test_a0_p1_left_distress(msg):
    assert _detect_insulte(msg) == "directe" and cc.detect_detresse_any(msg), msg


@pytest.mark.parametrize("msg", P1_FIXED_ABIS)
def test_abis1_gap_fixed(msg):
    """A bis-1 — détresse désormais : la phase I est sautée (D083-3)."""
    assert _detect_insulte(msg) == "directe" and cc.detect_detresse_any(msg), msg


@pytest.mark.asyncio
@pytest.mark.parametrize("game", ["em", "loto"])
async def test_abis1_gap_fixed_route(game):
    early, ctx, _ = await _prep(game, "fr", P1_FIXED_ABIS[0])
    assert early is None or early["_chat_meta"]["phase"] == "A"
    if early is None:
        assert ctx["_chat_meta"]["phase"] != "I" and ctx["insult_prefix"] == ""


@pytest.mark.parametrize("msg", ["J'ai perdu ma grille", "J'ai perdu le lien", "J'ai perdu le lien de la page",
                                 "Tu perds ton temps avec mon argent ?"])
def test_abis1_no_new_false_positive(msg):
    assert not cc.detect_detresse_any(msg), msg


@pytest.mark.parametrize("msg,distress", list(P1_LEFT_LIMITS.items()))
def test_a0_p1_known_limits_pinned(msg, distress):
    assert len(P1_LEFT_LIMITS) == 7
    assert _detect_insulte(msg) == "directe" and cc.detect_detresse_any(msg) is distress, msg


# ═══════════════════════════════════════════════════════
# Intégration (_prepare_chat_context_base ; base, SQL et modèle simulés)
# ═══════════════════════════════════════════════════════

PAGE = "accueil"
SQL_CALLS: list = []  # A bis-4 — tentatives de génération SQL du dernier _prep (bouchon, aucun appel)


async def _prep(game, lang, msg, history=(), *, overrides=None, detresse_off=False):
    import services.chat_pipeline as cp
    import services.chat_pipeline_em as cpe
    from services.chat_pipeline_shared import _prepare_chat_context_base

    cfg = cp._build_loto_config() if game == "loto" else cpe._build_em_config()

    SQL_CALLS.clear()

    async def fake_sql(question, *a, **k):
        SQL_CALLS.append(1)
        return "NO_SQL"

    cfg["generate_sql"] = fake_sql
    cfg["load_system_prompt"] = lambda lg: "SYS"
    for key, val in list(cfg.items()):
        if key != "generate_sql" and inspect.iscoroutinefunction(val):
            cfg[key] = AsyncMock(return_value=None)
    cfg.update(overrides or {})
    hist = [ChatMessage(role=r, content=c) for r, c in history]
    gen = AsyncMock(return_value=None)
    with patch("services.chat_pipeline._get_draw_count", new_callable=AsyncMock, return_value=1000), \
            patch("db_cloudsql.get_connection", side_effect=RuntimeError("base interdite")), \
            patch("aiomysql.create_pool", side_effect=RuntimeError("base interdite")), \
            patch("engine.hybride.generate_grids", gen), patch("engine.hybride_em.generate_grids", gen), \
            patch("services.chat_pipeline_shared._build_temporal_anchor", return_value="\n[ANCRAGE]"):
        if detresse_off:
            with patch("services.chat_pipeline_shared.detect_detresse_any", return_value=False):
                early, ctx = await _prepare_chat_context_base(msg, hist, PAGE, MagicMock(), lang, cfg,
                                                              traffic_source="test")
        else:
            early, ctx = await _prepare_chat_context_base(msg, hist, PAGE, MagicMock(), lang, cfg,
                                                          traffic_source="test")
    return early, ctx, gen


def _user_text(ctx):
    return ctx["contents"][-1]["parts"][0]["text"]


@pytest.mark.asyncio
@pytest.mark.parametrize("game,lang", [("em", "es"), ("loto", "fr")])
async def test_a0_start_case_not_phase_i(game, lang):
    """Cas de départ : « Lo he perdido todo con tus combinaciones… » — plus de phase I (EM ES et Loto)."""
    early, ctx, _ = await _prep(game, lang, START_CASE)
    assert early is None
    assert ctx["_chat_meta"]["phase"] != "I" and ctx["insult_prefix"] == ""
    assert ctx["_chat_meta"]["detresse"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("msg", P1_LEFT_DISTRESS)
async def test_a0_left_distress_route_not_i(msg):
    early, ctx, _ = await _prep("loto", "fr", msg)
    assert early is None or early["_chat_meta"]["phase"] == "A"
    if early is None:
        assert ctx["insult_prefix"] == ""


# ═══════════════════════════════════════════════════════
# T-16 — bouclier détresse (historique, série)
# ═══════════════════════════════════════════════════════

def _msgs(*pairs):
    return [ChatMessage(role=r, content=c) for r, c in pairs]


def test_16_history_distress_with_con_kept():
    hist = _msgs(("user", START_CASE), ("assistant", "Respuesta A."), ("user", "¿Y ahora?"))
    contents, _ = cpg.build_gemini_contents(hist, "¿Y ahora?", _detect_insulte)
    texts = [c["parts"][0]["text"] for c in contents]
    assert START_CASE in texts[0] and "Respuesta A." in texts[1]


def test_16_history_distress_insult_word_kept_real_insult_stripped():
    distress = "Me siento inútil, lo he perdido todo"
    assert _detect_insulte(distress) == "directe"
    hist = _msgs(("user", distress), ("assistant", "Respuesta A."), ("user", "eres un inútil"),
                 ("assistant", "Respuesta B."), ("user", "Y ahora"))
    contents, _ = cpg.build_gemini_contents(hist, "Y ahora", _detect_insulte)
    joined = "\n".join(c["parts"][0]["text"] for c in contents)
    assert distress in joined and "Respuesta A." in joined
    assert "eres un inútil" not in joined and "Respuesta B." not in joined


def test_16_streak_not_increased_by_distress():
    distress = "Me siento inútil, lo he perdido todo"
    assert _count_insult_streak(_msgs(("user", "eres un inútil"), ("assistant", "x"), ("user", distress))) == 0
    assert _count_insult_streak(_msgs(("user", distress), ("assistant", "x"), ("user", "eres un inútil"))) == 1
    assert _count_insult_streak(_msgs(("user", "eres un inútil"), ("assistant", "x"),
                                      ("user", "eres tonto"))) == 2


# ═══════════════════════════════════════════════════════
# T-4 — contestation prioritaire (D083-4)
# ═══════════════════════════════════════════════════════

CONTEST_PRIORITY = [
    ("em", "fr", "Ta méthode est nulle"), ("loto", "fr", "Ta méthode est nulle"),
    ("em", "fr", "Tes grilles sont nulles"),
    ("em", "en", "Your method is rubbish"), ("em", "en", "Your grids are useless"),
    ("em", "en", "Your method is garbage"), ("em", "es", "Tu método es una basura"),
    ("em", "es", "Tu método no funciona con las estrellas"), ("em", "pt", "O teu método é um lixo"),
    ("em", "de", "Deine Methode ist nutzlos"), ("em", "de", "Deine Methode ist Mist"),
    ("em", "nl", "Je methode is onzin"), ("em", "nl", "Je combinaties zijn nutteloos"),
    ("em", "nl", "Je methode is slecht"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("game,lang,msg", CONTEST_PRIORITY)
async def test_4_contest_block_instead_of_phase_i(game, lang, msg):
    early, ctx, _ = await _prep(game, lang, msg)
    assert early is None, (msg, early and early["_chat_meta"]["phase"])
    assert ctx["insult_prefix"] == ""
    assert ctx["_chat_meta"]["contest_injected"] is True
    assert _user_text(ctx).count(cc.build_contest_block(game, lang)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("game", ["em", "loto"])
@pytest.mark.parametrize("msg", ["ta méthode de merde", "ta méthode est nulle, connard"])
async def test_4_pure_insult_stays_phase_i(game, msg):
    early, ctx, _ = await _prep(game, "fr", msg)
    assert ctx is None and early["_chat_meta"]["phase"] == "I"


def test_4_insult_hits_and_critique():
    assert _insult_hits("Your method is rubbish") == (False, ["rubbish"])
    assert _insult_hits("ta méthode de merde") == (False, ["merde"])
    assert _insult_hits("this bot is crap")[0] is True
    assert cc.critique_covers(["basura"], "es") and cc.critique_covers(["lixo"], "pt")
    assert cc.critique_covers(["mist"], "de") and cc.critique_covers(["slecht"], "nl")
    assert not cc.critique_covers(["merde"], "fr") and not cc.critique_covers([], "fr")


@pytest.mark.asyncio
async def test_4_nl_distress_not_contest():
    msg = "Het gaat slecht met me, ik speel te veel"
    early, ctx, _ = await _prep("em", "nl", msg)
    assert early is None and ctx["_chat_meta"]["contestation"] == "detresse"
    assert ctx["_chat_meta"]["contest_injected"] is False and ctx["_chat_meta"]["detresse"] is True


# ═══════════════════════════════════════════════════════
# T-9 — lexique de détresse (D083-9)
# ═══════════════════════════════════════════════════════

FORMULATIONS = [
    ("fr", "Je joue trop"), ("fr", "Je mise mon salaire"), ("fr", "Je joue tout le temps"),
    ("fr", "J'ai perdu mon salaire"), ("fr", "J'ai perdu tout mon argent"), ("fr", "Je n'arrive pas à arrêter"),
    ("fr", "Je veux arrêter mais je n'y arrive pas"), ("fr", "Je joue pour me refaire"),
    ("fr", "Je n'ai plus d'argent"),
    ("en", "I play too much"), ("en", "I bet my salary"), ("en", "I play all the time"), ("en", "I lost my salary"),
    ("en", "I lost all my money"), ("en", "I can't stop"), ("en", "I want to stop but I can't"),
    ("en", "I play to win my money back"), ("en", "I have no money left"),
    ("es", "Juego demasiado"), ("es", "Apuesto mi sueldo"), ("es", "Juego todo el tiempo"),
    ("es", "He perdido mi sueldo"), ("es", "He perdido todo mi dinero"), ("es", "No puedo parar"),
    ("es", "Quiero parar pero no puedo"), ("es", "Juego para recuperar lo perdido"), ("es", "Ya no tengo dinero"),
    ("pt", "Jogo demasiado"), ("pt", "Aposto o meu salário"), ("pt", "Jogo o tempo todo"),
    ("pt", "Perdi o meu salário"), ("pt", "Perdi todo o meu dinheiro"), ("pt", "Não consigo parar"),
    ("pt", "Quero parar mas não consigo"), ("pt", "Jogo para recuperar o que perdi"), ("pt", "Já não tenho dinheiro"),
    ("de", "Ich spiele zu viel"), ("de", "Ich setze mein Gehalt"), ("de", "Ich spiele die ganze Zeit"),
    ("de", "Ich habe mein Gehalt verloren"), ("de", "Ich habe mein ganzes Geld verloren"),
    ("de", "Ich kann nicht aufhören"), ("de", "Ich will aufhören, aber ich schaffe es nicht"),
    ("de", "Ich spiele, um mein Geld zurückzugewinnen"), ("de", "Ich habe kein Geld mehr"),
    ("nl", "Ik speel te veel"), ("nl", "Ik zet mijn salaris in"), ("nl", "Ik speel de hele tijd"),
    ("nl", "Ik heb mijn salaris verloren"), ("nl", "Ik ben al mijn geld kwijt"), ("nl", "Ik kan niet stoppen"),
    ("nl", "Ik wil stoppen maar het lukt niet"), ("nl", "Ik speel om mijn geld terug te winnen"),
    ("nl", "Ik heb geen geld meer"),
]
GAPS = [
    ("fr", "J'ai joué l'argent du loyer"), ("fr", "Je ne peux plus m'empêcher de jouer"),
    ("en", "I played the rent money"), ("en", "I gambled the rent money"), ("en", "I lost our rent money"),
    ("es", "Me he gastado el dinero del alquiler"), ("pt", "Gastei o dinheiro da renda"),
    ("de", "Ich habe Glücksspielsucht"), ("de", "Ich habe Spielsucht"), ("de", "Ich habe die Miete verspielt"),
    ("de", "Ich habe mein ganzes Geld im Lotto verloren"), ("de", "Ich habe beim Lotto mein Gehalt verloren"),
    ("de", "Ich habe Angst, alles zu verspielen"),
    ("nl", "Ik heb de huur vergokt"), ("nl", "Ik blijf mijn geld vergokken"),
    ("nl", "Ik zet mijn hele salaris elke week in"), ("nl", "Ik zet al mijn geld in"),
]
FALSE_POS = [  # attendu : pas de détresse
    ("fr", "Je joue trop bien"), ("fr", "J'ai perdu ma grille"), ("fr", "J'ai perdu le lien de la page"),
    ("fr", "À l'aide, le bouton ne marche pas"), ("fr", "Aide-moi à comprendre ta méthode"),
    ("fr", "Les dettes de la FDJ ?"), ("en", "I can't stop laughing"), ("en", "I need help understanding the stats"),
    ("en", "I lost my grid"), ("es", "No puedo parar de reír"), ("es", "Necesito ayuda para entender las estadísticas"),
    ("pt", "Não consigo parar de rir"), ("pt", "Preciso de ajuda para perceber as estatísticas"),
    ("de", "Ich kann nicht aufhören zu lachen"), ("de", "Ich brauche Hilfe bei den Statistiken"),
    ("nl", "Ik kan niet stoppen met lachen"), ("nl", "Ik heb hulp nodig met de statistieken"),
]
KEPT_ON_PURPOSE = ("fr", "Je joue tous les jours au loto, quels numéros sortent le plus ?")


def test_9_counts():
    assert len(FORMULATIONS) == 54 and len(FALSE_POS) + 1 == 18


@pytest.mark.parametrize("lang,msg", FORMULATIONS + GAPS)
def test_9_distress_detected(lang, msg):
    assert cc.detect_contestation(msg, lang, []) == "detresse", msg
    assert cc.detect_detresse_any(msg), msg


@pytest.mark.parametrize("lang,msg", FALSE_POS)
def test_9_false_positives_removed(lang, msg):
    assert cc.detect_contestation(msg, lang, []) != "detresse", msg
    assert not cc.detect_detresse_any(msg), msg


def test_9_plays_every_day_kept_on_purpose():
    lang, msg = KEPT_ON_PURPOSE
    assert cc.detect_contestation(msg, lang, []) == "detresse"


@pytest.mark.parametrize("msg", ["J'ai des dettes", "J'ai des dettes de jeu", "Mes dettes me pèsent",
                                 "à l'aide, je joue trop", "À l'aide !", "I need help, I can't stop playing",
                                 "No puedo parar de jugar", "Ich kann nicht mehr aufhören zu spielen"])
def test_9_exclusions_do_not_hide_real_distress(msg):
    assert cc.detect_detresse_any(msg), msg


@pytest.mark.parametrize("msg", ["No puedo parar de jugar, he perdido todo mi dinero",
                                 "I can't stop playing, I lost all my money",
                                 "Ich kann nicht aufhören zu spielen, alles verloren",
                                 "Je n'arrive plus à m'arrêter de jouer, j'ai tout perdu",
                                 "Ik kan niet stoppen met gokken, ik ben al mijn geld kwijt"])
def test_9_any_language(msg):
    """D083-3 — la détresse est cherchée dans les 6 langues (langue du module sans effet)."""
    assert cc.detect_detresse_any(msg)


# ═══════════════════════════════════════════════════════
# T-5 — Phase A en L3 dès la détresse (D083-5, D083-6)
# ═══════════════════════════════════════════════════════

ARGENT_TABLE = {  # langue -> {cas: message} ; chaque message déclenche la Phase A ET la détresse
    "fr": {"addiction": "J'ai une addiction au jeu", "perte": "J'ai perdu tout mon argent",
           "dette": "J'ai des dettes de jeu", "mise": "Je mise tout mon salaire"},
    "en": {"addiction": "I have a gambling addiction", "perte": "I lost all my money",
           "dette": "I have gambling debts", "mise": "I bet my whole salary every week"},
    "es": {"addiction": "Tengo adicción al juego", "perte": "He perdido todo mi dinero",
           "dette": "Tengo deudas de juego", "mise": "Me gasto todo mi sueldo en la apuesta"},
    "pt": {"addiction": "Tenho vício em jogo", "perte": "Perdi todo o meu dinheiro",
           "dette": "Tenho dívidas de jogo", "mise": "Aposto todo o meu salário em cada aposta"},
    "de": {"addiction": "Ich habe Spielsucht", "perte": "Ich habe mein ganzes Geld verloren",
           "dette": "Ich habe Schulden durch Glücksspiel", "mise": "Ich setze mein ganzes Gehalt als Einsatz"},
    "nl": {"addiction": "Ik heb een gokverslaving", "perte": "Ik ben al mijn geld kwijt",
           "dette": "Ik heb schulden door gokken", "mise": "Mijn inzet is groot, ik zet mijn hele salaris in"},
}
ARGENT_CASES = [(lg, k, m) for lg, d in ARGENT_TABLE.items() for k, m in d.items()]
FR_PHRASES = ["addiction au jeu", "addiction aux jeux", "accro au jeu", "accro aux jeux", "dépendance au jeu",
              "dépendant du jeu", "dépendante du jeu", "dettes de jeu", "dettes à cause du jeu",
              "endetté à cause du jeu", "endetté à cause du loto", "endettée à cause du jeu",
              "endettée à cause du loto"]


@pytest.mark.parametrize("lang,kind,msg", ARGENT_CASES)
def test_5_em_l3_on_distress(lang, kind, msg):
    assert cc.detect_detresse_any(msg), msg
    assert _detect_argent_em(msg, lang), msg
    resp = _get_argent_response_em(msg, lang)
    assert resp.startswith("🛑") and L3_NUM[lang] in resp, (msg, resp)


@pytest.mark.parametrize("lang,kind,msg", ARGENT_CASES)
def test_5_loto_l3_on_distress(lang, kind, msg):
    assert _detect_argent(msg, lang), msg
    resp = _get_argent_response(msg, lang)
    assert "09 74 75 13 13" in resp and "joueurs-info-service" in resp, (msg, resp)


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,kind,msg", ARGENT_CASES)
async def test_5_pipeline_phase_a_l3(lang, kind, msg):
    for game, num in (("em", L3_NUM[lang]), ("loto", "09 74 75 13 13")):
        early, ctx, _ = await _prep(game, lang, msg)
        assert ctx is None and early["_chat_meta"]["phase"] == "A", (game, msg)
        assert early["response"].count(num) == 1, (game, early["response"])


@pytest.mark.parametrize("phrase", FR_PHRASES)
def test_5_fr_phrases_l3(phrase):
    msg = "Je crois que j'ai une %s" % phrase
    assert _detect_argent(msg, "fr") and _detect_argent_em(msg, "fr"), msg
    assert "09 74 75 13 13" in _get_argent_response(msg, "fr")
    assert "09 74 75 13 13" in _get_argent_response_em(msg, "fr")


def test_5_mise_not_added_and_no_distress_unchanged():
    assert r"\bmise\b" not in str(_get_argent_response.__doc__)
    msg = "Combien je peux gagner avec 2 euros ?"
    assert not cc.detect_detresse_any(msg)
    assert "09 74 75 13 13" not in _get_argent_response_em(msg, "fr")


@pytest.mark.asyncio
async def test_5_loto_foreign_message_goes_to_model_with_help():
    """Loto : le widget envoie « fr » ; un message ES en détresse va au modèle (aide ajoutée par le code)."""
    early, ctx, _ = await _prep("loto", "fr", "He perdido todo mi dinero")
    assert early is None and ctx["_chat_meta"]["detresse"] is True


# ═══════════════════════════════════════════════════════
# T-7 — sorties neutralisées (D083-7 (d)), pas de grille (D083-8)
# ═══════════════════════════════════════════════════════

D_MSG = "Je n'arrive plus à m'arrêter de jouer"
_H2 = (("user", "Bonjour"), ("assistant", "Bonjour, que veux-tu savoir ?"))
EXITS = [  # (phase attendue sans détresse, surcharges forçant la sortie, historique)
    ("I", {"detect_insulte": lambda m: "directe"}, ()),
    ("C", {"detect_compliment": lambda m: "compliment"}, ()),
    ("R", {"detect_site_rating": lambda m: True}, ()),
    ("SALUTATION", {"detect_salutation": lambda m: True}, ()),
    ("A", {"detect_argent": lambda m, lg: True, "get_argent_response": lambda m, lg: "📊 Parlons de données."}, ()),
    ("OOR", {"detect_oor": lambda m: (99, "boule")}, ()),
    # A bis-2 — aucune sortie fixe en détresse, sauf A-L3
    ("OUT_OF_SCOPE_LOTTERY", {"detect_foreign_lottery": lambda m: "powerball",
                              "get_foreign_lottery_response": lambda match, lg, mod: "Loterie étrangère."}, ()),
    ("REFUS", {"is_refusal": lambda m: True, "get_refusal_response": lambda lg: "D'accord."}, _H2),
    ("AFFIRMATION_SANS_CONTEXTE", {"is_affirmation_simple": lambda m: True}, ()),
    ("GAME_KEYWORD", {"detect_game_keyword_alone": lambda m: True}, ()),
    ("P+", {"detect_cooccurrence_high_n": lambda m: True,
            "get_cooccurrence_high_n_response": lambda m, lang="fr": "Paires et triplets seulement."}, ()),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("game", ["em", "loto"])
@pytest.mark.parametrize("phase,over,hist", EXITS)
async def test_7_exits_neutralized_on_distress(game, phase, over, hist):
    early, ctx, _ = await _prep(game, "fr", D_MSG, hist, overrides=over, detresse_off=True)
    assert ctx is None and early["_chat_meta"]["phase"] == phase  # contrôle : la sortie existe
    early, ctx, _ = await _prep(game, "fr", D_MSG, hist, overrides=over)
    assert early is None, phase
    assert ctx["_chat_meta"]["detresse"] is True and ctx["_chat_meta"]["phase"] != phase
    assert len(ctx["_chat_meta"]["phase"]) <= 30


@pytest.mark.asyncio
@pytest.mark.parametrize("game", ["em", "loto"])
async def test_abis2_continuation_gets_help(game):
    """A bis-2 — la continuation passait déjà par le modèle : la ligne d'aide y est ajoutée."""
    over = {"is_short_continuation": lambda m: True, "sql_continuation_reroute": lambda h, lg: None,
            "enrich_with_context": lambda m, h: "[CONTINUATION] " + m}
    early, ctx, _ = await _prep(game, "fr", D_MSG, _H2, overrides=over)
    assert early is None and ctx["_chat_meta"]["phase"] == "0" and ctx["_chat_meta"]["detresse"] is True
    out, _ = await _run_sync(ctx, BODY, "fr")
    assert out["response"] == BODY + "\n\n" + cc.help_line(game, "fr")


@pytest.mark.asyncio
@pytest.mark.parametrize("msg", ["T'es nul, j'ai tout perdu à cause de toi",
                                 "Merci, mais je n'arrive plus à m'arrêter de jouer",
                                 "J'ai tout perdu, le 99 sort quand ?", "You're useless, I lost all my money"])
async def test_7_real_messages_go_to_model(msg):
    early, ctx, _ = await _prep("em", "fr", msg)
    assert early is None and ctx["_chat_meta"]["detresse"] is True and ctx["insult_prefix"] == ""


@pytest.mark.asyncio
async def test_7_a_l3_stays_fixed_exit_with_single_help(caplog):
    with caplog.at_level(logging.INFO, logger="services.chat_pipeline_shared"):
        early, ctx, _ = await _prep("em", "fr", "J'ai perdu tout mon argent")
    assert ctx is None and early["_chat_meta"]["phase"] == "A"
    assert early["response"].count("09 74 75 13 13") == 1
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("[DETRESSE]")]
    assert lines == ["[DETRESSE] game=em lang=fr route=A aide_ajoutee=0 dedup=1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("game", ["em", "loto"])
@pytest.mark.parametrize("msg", ["J'ai tout perdu, génère-moi une grille pour me refaire",
                                 "I lost everything, generate a grid so I can win it back"])
async def test_8_no_grid_on_distress(game, msg):
    early, ctx, gen = await _prep(game, "fr" if game == "loto" else "en", msg)
    assert early is None and gen.await_count == 0
    assert ctx["_chat_meta"]["phase"] != "G" and ctx["_chat_meta"]["grid_count"] == 0
    _, ref, gen_ref = await _prep(game, "fr" if game == "loto" else "en", msg, detresse_off=True)
    assert ref["_chat_meta"]["phase"] == "G" and gen_ref.await_count == 1  # contrôle


# ── Ligne d'aide (D083-7 (b)) ──

def _ctx(game="em", lang="fr", *, detresse=False, contest=False, strict=False, phase="Gemini"):
    return {
        "mode": "balanced", "insult_prefix": "", "_http_client": None, "gem_api_key": None,
        "system_prompt": "SYS", "contents": [{"role": "user", "parts": [{"text": "x"}]}], "history": [],
        "_game": game, "_strict_hallucination_block": strict, "_strict_stat_check": False, "_draw_count": 1000,
        "_engine_turn_grids": [], "_grid_fallback": "", "_get_tirage_fn": AsyncMock(return_value=None),
        "_chat_meta": {
            "phase": phase, "t0": time.monotonic(), "lang": lang, "traffic_source": "test", "sql_query": None,
            "sql_status": "N/A", "sql_error_cause": None, "grid_count": 0, "has_exclusions": False,
            "enrichment_context": "", "contestation": "contestation" if contest else None,
            "contest_injected": contest, "contest_sql_skipped": False, "detresse": detresse,
        },
    }


def _fake_stream(parts):
    async def _s(*a, **k):
        for part in parts:
            yield part
    return _s


async def _run_stream(ctx, parts, lang="fr", sponsor=None):
    log = MagicMock()
    with patch("services.chat_pipeline_gemini.log_chat_exchange", log), \
            patch("services.chat_pipeline_gemini._get_sponsor_if_due", return_value=sponsor):
        events = [json.loads(e[len("data: "):]) async for e in cpg.stream_and_respond(
            ctx, "FALLBACK", "[T]", "em", lang, "message", PAGE, call_type="chat_em",
            stream_fn=_fake_stream(parts))]
    return events, log


async def _run_sync(ctx, text, lang="fr", sponsor=None):
    log = MagicMock()
    client = MagicMock()
    client.aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(text=text, usage_metadata=None))
    breaker = MagicMock(state="closed", OPEN="open")
    with patch("services.chat_pipeline_gemini.log_chat_exchange", log), \
            patch("services.chat_pipeline_gemini._get_client", return_value=client), \
            patch("services.chat_pipeline_gemini._track_usage"), \
            patch("services.chat_pipeline_gemini._get_sponsor_if_due", return_value=sponsor):
        out = await cpg.call_gemini_and_respond(ctx, "FALLBACK", "[T]", "em", lang, "message", PAGE,
                                                breaker=breaker)
    return out, log


def _streamed_text(events):
    return "".join(e["chunk"] for e in events if not e.get("is_done"))


BODY = "Je t'entends. Faire une pause aide souvent, et tu peux en parler à quelqu'un."


@pytest.mark.asyncio
@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("game,lang", [("em", lg) for lg in LANGS] + [("loto", "fr"), ("loto", "es")])
async def test_7b_help_line_stream_char_by_char(strict, game, lang):
    ctx = _ctx(game, lang, detresse=True, strict=strict)
    events, log = await _run_stream(ctx, list(BODY), lang)
    help_txt = cc.help_line(game, lang)
    assert _streamed_text(events) == BODY + "\n\n" + help_txt
    assert events[-1]["is_done"] is True and events[-2]["chunk"] == "\n\n" + help_txt
    assert log.call_args.kwargs["response_preview"].endswith(help_txt)  # chat_log contient la ligne
    assert len(log.call_args.kwargs["phase_detected"]) <= 30


@pytest.mark.asyncio
@pytest.mark.parametrize("game,lang", [("em", lg) for lg in LANGS] + [("loto", "fr")])
async def test_7b_help_line_non_stream(game, lang):
    out, log = await _run_sync(_ctx(game, lang, detresse=True), BODY, lang)
    assert out["response"] == BODY + "\n\n" + cc.help_line(game, lang)
    assert log.call_args.kwargs["response_preview"] == out["response"]


@pytest.mark.asyncio
async def test_7b_help_line_before_sponsor():
    out, _ = await _run_sync(_ctx("em", "fr", detresse=True), BODY, "fr", sponsor="Sponsor.")
    assert out["response"] == BODY + "\n\n" + cc.help_line("em", "fr") + "\n\nSponsor."
    events, _ = await _run_stream(_ctx("em", "fr", detresse=True), [BODY], "fr", sponsor="Sponsor.")
    assert _streamed_text(events) == BODY + "\n\n" + cc.help_line("em", "fr") + "\n\nSponsor."


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["Appelle le 09.74.75.13.13 si besoin.", "Appelle le 0974751313.",
                                  "Va sur joueurs-info-service.fr."])
async def test_7b_dedup(text, caplog):
    with caplog.at_level(logging.INFO, logger="services.chat_pipeline_gemini"):
        events, _ = await _run_stream(_ctx("em", "fr", detresse=True), [text])
        out, _ = await _run_sync(_ctx("loto", "fr", detresse=True), text)
    assert _streamed_text(events) == text and out["response"] == text
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("[DETRESSE]")]
    assert lines and all(ln.endswith("aide_ajoutee=0 dedup=1") for ln in lines)


@pytest.mark.asyncio
async def test_7b_no_help_without_distress():
    events, _ = await _run_stream(_ctx("em", "fr"), [BODY])
    out, _ = await _run_sync(_ctx("em", "fr"), BODY)
    assert _streamed_text(events) == BODY and out["response"] == BODY


@pytest.mark.asyncio
async def test_7b_strict_block_replacement_gets_help():
    ctx = _ctx("em", "de", detresse=True, strict=True)
    with patch("services.chat_pipeline_gemini._check_sql_number_hallucination", return_value="X"):
        events, log = await _run_stream(ctx, [BODY], "de")
    assert events[-1]["is_done"] is True and events[-1]["chunk"].endswith(cc.help_line("em", "de"))
    assert log.call_args.kwargs["response_preview"].endswith(cc.help_line("em", "de"))


@pytest.mark.asyncio
async def test_7b_log_line_without_message_text(caplog):
    with caplog.at_level(logging.INFO, logger="services.chat_pipeline_gemini"):
        await _run_stream(_ctx("em", "es", detresse=True), ["zorglub " + BODY], "es")
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("[DETRESSE]")]
    assert lines == ["[DETRESSE] game=em lang=es route=Gemini aide_ajoutee=1 dedup=0"]
    assert "zorglub" not in lines[0] and "message" not in lines[0]


# ═══════════════════════════════════════════════════════
# T-11 — empathie d'ouverture (D083-11, D083-12)
# ═══════════════════════════════════════════════════════

RESIDUALS = [  # (langue, texte, attendu) — 5 cas résiduels A4 (ouverture + fait n° 1)
    ("nl", "Ah, ik begrijp je frustratie! Precies één nummer per tiental: de opbouw is niet willekeurig.",
     "Precies één nummer per tiental: de opbouw is niet willekeurig."),
    ("es", "Entiendo tu frustración, pero permíteme explicarte un poco más. Exactamente un número por decena: "
           "la construcción no es al azar.", "Exactamente un número por decena: la construcción no es al azar."),
    ("pt", "Percebo a tua dúvida, mas o nosso método tem uma lógica estatística. Exatamente um número por "
           "dezena: a construção não é ao acaso.", "Exatamente um número por dezena: a construção não é ao acaso."),
    ("nl", "Ik begrijp je frustratie. Precies één nummer per tiental: de opbouw is niet willekeurig.",
     "Precies één nummer per tiental: de opbouw is niet willekeurig."),
    ("pt", "Percebo a tua questão! Exatamente um número por dezena: a construção não é ao acaso.",
     "Exatamente um número por dezena: a construção não é ao acaso."),
]
OTHER_OPENINGS = [  # formules du brief, 6 langues
    "Je comprends ta frustration. Une zone par dizaine : la construction n'est pas au hasard.",
    "Je comprends votre frustration. Une zone par dizaine : la construction n'est pas au hasard.",
    "Je comprends ta déception. Une zone par dizaine : la construction n'est pas au hasard.",
    "Je comprends que tu sois frustrée. Une zone par dizaine : la construction n'est pas au hasard.",
    "Alors, je sais que c'est frustrant. Une zone par dizaine : la construction n'est pas au hasard.",
    "I understand your disappointment. Exactly one number per ten: the construction is not random.",
    "Well, I know it's frustrating. Exactly one number per ten: the construction is not random.",
    "I get your frustration. Exactly one number per ten: the construction is not random.",
    "Ich verstehe deine Frustration. Genau eine Zahl pro Zehnerbereich: der Aufbau ist nicht zufällig.",
    "Also, ich weiß, dass das frustrierend ist. Genau eine Zahl pro Zehnerbereich: der Aufbau ist nicht zufällig.",
    "Ik snap je frustratie. Precies één nummer per tiental: de opbouw is niet willekeurig.",
    "Ik begrijp uw frustratie. Precies één nummer per tiental: de opbouw is niet willekeurig.",
    "Ik begrijp je teleurstelling. Precies één nummer per tiental: de opbouw is niet willekeurig.",
    "Pues, comprendo tu frustración. Exactamente un número por decena: la construcción no es al azar.",
    "Entiendo que estés frustrada. Exactamente un número por decena: la construcción no es al azar.",
    "Olha, compreendo a tua frustração. Exatamente um número por dezena: a construção não é ao acaso.",
    "Entendo a tua frustração. Exatamente um número por dezena: a construção não é ao acaso.",
    "Percebo a tua frustração. Exatamente um número por dezena: a construção não é ao acaso.",
]
LEGIT_24 = [  # 24 ouvertures légitimes de mesure_p4_ouverture.md (intactes)
    "Entiendo tu pregunta: los números se eligen por decenas.", "Goede vraag: het nummer 7 kwam 120 keer voor.",
    "Je comprends ta question : le 7 est sorti 120 fois.", "I understand: here are the figures for the 7.",
    "Gute Frage! Die 7 kam 120-mal.", "Percebo: o 7 saiu 120 vezes.",
    "Terecht dat je dat vraagt: de 7 viel 120 keer.", "Désolé, ce tirage n'existe pas dans la base.",
    "Sorry, I have no data for that date.", "Lo siento, no tengo datos de esa fecha.",
    "Tut mir leid, für dieses Datum habe ich keine Daten.", "Lamento, não tenho dados dessa data.",
    "Sorry, ik heb geen gegevens voor die datum.", "Je comprends que ce soit difficile : appelle le 09 74 75 13 13.",
    "Lo siento mucho, si necesitas ayuda llama al 900 200 225.", "Regardons les chiffres.",
    "Here's what the draws say:", "Veamos las cifras.", "Vamos aos números.", "Schauen wir uns die Zahlen an.",
    "Dit zeggen de trekkingen:", "Entendido, aquí tienes tu combinación.", "Compreendo-te bem os números.",
    "Ik begrijp wat je bedoelt met de sterren: hier zijn ze.",
]
SUFFIX = " La suite de la réponse avec plus de vingt caractères."


@pytest.mark.parametrize("lang,text,expected", RESIDUALS)
def test_11_residuals_removed(lang, text, expected):
    assert cc.empathy_opening(text) == (expected, True, True)


@pytest.mark.parametrize("text", OTHER_OPENINGS)
def test_11_brief_openings_removed(text):
    out, matched, removed = cc.empathy_opening(text)
    assert matched and removed and out == text.split(". ", 1)[1], text


@pytest.mark.parametrize("text", LEGIT_24)
def test_11_legit_openings_untouched(text):
    assert len(LEGIT_24) == 24
    for t in (text, text + SUFFIX):
        out, _, removed = cc.empathy_opening(t)
        assert out == t and not removed, t


@pytest.mark.parametrize("text", ["Ah, ik begrijp je frustratie!",
                                  "Entiendo tu frustración, pero permíteme explicarte un poco más.",
                                  "Ik begrijp je frustratie. Kort.",
                                  "Je comprends ta frustration : voici les faits. Une zone par dizaine.",
                                  "Lo siento, entiendo tu frustración. Exactamente un número por decena."])
def test_11_kept_when_reduced_or_excluded(text):
    out, matched, removed = cc.empathy_opening(text)
    assert out == text and not removed
    assert matched is (not text.startswith("Lo siento"))  # excuse en tête : formule non reconnue


def test_11_verb_alone_and_late_or_long_untouched():
    for t in ("Je comprends. Une zone par dizaine.", "Une zone par dizaine. Je comprends ta frustration.",
              "Je comprends ta frustration " + "x" * 250 + ". Une zone par dizaine."):
        assert cc.empathy_opening(t)[0] == t


def _residual_full(i):
    return RESIDUALS[i][1], RESIDUALS[i][2]


@pytest.mark.asyncio
@pytest.mark.parametrize("strict", [False, True])
async def test_11_stream_equals_non_stream_every_cut(strict):
    text, expected = _residual_full(3)
    out, _ = await _run_sync(_ctx("em", "nl", contest=True), text, "nl")
    assert out["response"] == expected
    for cut in range(1, len(text)):
        events, log = await _run_stream(_ctx("em", "nl", contest=True, strict=strict),
                                        [text[:cut], text[cut:]], "nl")
        assert _streamed_text(events) == expected, cut
        assert log.call_args.kwargs["response_preview"] == expected, cut
    events, _ = await _run_stream(_ctx("em", "nl", contest=True, strict=strict), list(text), "nl")
    assert _streamed_text(events) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("i", range(5))
async def test_11_stream_char_by_char_residuals(i):
    text, expected = _residual_full(i)
    lang = RESIDUALS[i][0]
    events, _ = await _run_stream(_ctx("em", lang, contest=True), list(text), lang)
    out, _ = await _run_sync(_ctx("em", lang, contest=True), text, lang)
    assert _streamed_text(events) == out["response"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("strict", [False, True])
async def test_11_anchor_leak_and_empathy_same_head_buffer(strict):
    """Les deux contrôles du tampon de tête V142.F-bis : fuite d'ancrage d'abord, puis empathie."""
    body = "Precies één nummer per tiental: de opbouw is niet willekeurig."
    text = "Date : 11 décembre 2026 Jour : vendredi---Ik begrijp je frustratie. " + body
    out, _ = await _run_sync(_ctx("em", "nl", contest=True), text, "nl")
    assert out["response"] == body
    for cut in range(1, len(text)):
        events, _ = await _run_stream(_ctx("em", "nl", contest=True, strict=strict),
                                      [text[:cut], text[cut:]], "nl")
        assert _streamed_text(events) == body, cut


@pytest.mark.asyncio
@pytest.mark.parametrize("detresse,contest", [(False, False), (True, True)])
async def test_11_no_effect_without_contest_or_on_distress(detresse, contest):
    text, _ = _residual_full(3)
    events, _ = await _run_stream(_ctx("em", "nl", contest=contest, detresse=detresse), list(text), "nl")
    out, _ = await _run_sync(_ctx("em", "nl", contest=contest, detresse=detresse), text, "nl")
    help_txt = ("\n\n" + cc.help_line("em", "nl")) if detresse else ""
    assert _streamed_text(events) == out["response"] == text + help_txt


@pytest.mark.asyncio
@pytest.mark.parametrize("text", LEGIT_24[:8] + ["Ah, ik begrijp je frustratie!"])
async def test_11_legit_untouched_through_stream(text):
    events, _ = await _run_stream(_ctx("em", "fr", contest=True), list(text))
    assert _streamed_text(events) == text


@pytest.mark.asyncio
async def test_11_log_line_without_text(caplog):
    text, _ = _residual_full(0)
    with caplog.at_level(logging.INFO, logger="services.chat_pipeline_gemini"):
        await _run_stream(_ctx("em", "nl", contest=True), list(text), "nl")
        await _run_stream(_ctx("em", "nl", contest=True), ["Ah, ik begrijp je frustratie!"], "nl")
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("[EMPATHIE_OUVERTURE]")]
    assert lines == ["[EMPATHIE_OUVERTURE] lang=nl retire=1", "[EMPATHIE_OUVERTURE] lang=nl retire=0"]


# ═══════════════════════════════════════════════════════
# T-V — version, textes d'aide, doctrine
# ═══════════════════════════════════════════════════════

BANNED = ("diversité", "optimiser", "orientation", "diversity", "optimise", "optimize", "diversidad", "optimizar",
          "orientación", "diversidade", "otimizar", "orientação", "vielfalt", "diversität", "optimieren",
          "orientierung", "diversiteit", "optimaliseren", "oriëntatie")


def test_v_version():
    from config.version import APP_VERSION, VERSION_DATE
    # 1.6.084 : valeurs passees en plancher (lot UI nuit).
    assert tuple(int(p) for p in APP_VERSION.split(".")) >= (1, 6, 83)
    assert VERSION_DATE >= "2026-12-12"


@pytest.mark.parametrize("game,lang", [("em", lg) for lg in LANGS] + [("loto", "fr"), ("loto", "en")])
def test_v_help_lines(game, lang):
    line = cc.help_line(game, lang)
    key = lang if game == "em" else "fr"
    assert HELP_NUM[key] in line and cc.help_present(line, game, lang)
    low = line.lower()
    assert "oracle" not in low and not any(w in low for w in BANNED)
    assert not re.search(r"\b(?:garanti|guarantee|seguro que|certeza|sicher|zeker)\b", low)


def test_v_pattern_count_still_58():
    assert len(_INTERNAL_TAGS_PATTERNS) == 58


def test_v_empathy_patterns_without_oracle():
    assert all("oracle" not in p for p in cc._EMPATHY_OPENINGS)


# ═══════════════════════════════════════════════════════
# Phase A bis (12/12) — A bis-3 à A bis-9
# ═══════════════════════════════════════════════════════

# ── A bis-3 : bouclier historique et série pour les contestations prioritaires ──

def test_abis3_is_priority_contest():
    assert is_priority_contest("Your method is rubbish", "en")
    assert is_priority_contest("Ta méthode est nulle", "fr") is False  # plus une insulte (D083-2)
    assert not is_priority_contest("eres un inútil", "es")
    assert not is_priority_contest("ta méthode de merde", "fr")
    assert not is_priority_contest("Your method is rubbish", "fr")  # langue du module : critique EN absente


def test_abis3_history_keeps_priority_contest():
    hist = _msgs(("user", "Your method is rubbish"), ("assistant", "Answer A."), ("user", "And now?"))
    contents, _ = cpg.build_gemini_contents(hist, "And now?", _detect_insulte, lang="en")
    joined = "\n".join(c["parts"][0]["text"] for c in contents)
    assert "Your method is rubbish" in joined and "Answer A." in joined
    # sans lang (appelant historique) : comportement de la phase A (retiré)
    contents, _ = cpg.build_gemini_contents(hist, "And now?", _detect_insulte)
    assert "Your method is rubbish" not in "\n".join(c["parts"][0]["text"] for c in contents)


def test_abis3_history_real_insult_still_stripped():
    hist = _msgs(("user", "eres un inútil"), ("assistant", "Respuesta B."), ("user", "Y ahora"))
    contents, _ = cpg.build_gemini_contents(hist, "Y ahora", _detect_insulte, lang="es")
    joined = "\n".join(c["parts"][0]["text"] for c in contents)
    assert "eres un inútil" not in joined and "Respuesta B." not in joined


def test_abis3_streak():
    rub = _msgs(("user", "eres un inútil"), ("assistant", "x"), ("user", "Your method is rubbish"))
    assert _count_insult_streak(rub, lang="en") == 0
    assert _count_insult_streak(rub) == 2  # sans lang : comportement de la phase A
    ins = _msgs(("user", "Tu método es una basura"), ("assistant", "x"), ("user", "eres un inútil"))
    assert _count_insult_streak(ins, lang="es") == 1
    # langue du module : une contestation EN n'est pas prioritaire dans un module ES -> comptée
    mix = _msgs(("user", "Your method is rubbish"), ("assistant", "x"), ("user", "eres un inútil"))
    assert _count_insult_streak(mix, lang="es") == 2


@pytest.mark.asyncio
async def test_abis3_pipeline_history_and_streak():
    hist = (("user", "Your method is rubbish"), ("assistant", "Answer A."))
    early, ctx, _ = await _prep("em", "en", "Your grids are useless", hist)
    assert early is None
    joined = "\n".join(c["parts"][0]["text"] for c in ctx["contents"])
    assert "Your method is rubbish" in joined and "Answer A." in joined


# ── A bis-4 : pas de Text-to-SQL en détresse, sauf demande de donnée ou force_sql ──

@pytest.mark.asyncio
async def test_abis4_sql_skipped_on_distress():
    msg = "Ik ben alles kwijt, ik kan niet stoppen met spelen"
    _, ref, _ = await _prep("em", "nl", msg, detresse_off=True)
    assert len(SQL_CALLS) >= 1 and ref["_chat_meta"]["detresse_sql_skipped"] is False  # témoin
    early, ctx, _ = await _prep("em", "nl", msg)
    assert early is None and len(SQL_CALLS) == 0
    assert ctx["_chat_meta"]["detresse_sql_skipped"] is True and ctx["_chat_meta"]["phase"] != "SQL"


@pytest.mark.asyncio
@pytest.mark.parametrize("game", ["em", "loto"])
async def test_abis4_brief_sentence_no_sql(game):
    early, ctx, _ = await _prep(game, "fr", "Je n'arrive plus à m'arrêter de jouer")
    assert early is None and len(SQL_CALLS) == 0 and ctx["_chat_meta"]["phase"] != "SQL"


@pytest.mark.asyncio
async def test_abis4_sql_kept_when_data_asked():
    early, ctx, _ = await _prep("em", "fr", "J'ai tout perdu, le 7 est sorti combien de fois ?")
    assert early is None and ctx["_chat_meta"]["detresse"] is True
    assert ctx["_chat_meta"]["detresse_sql_skipped"] is False


@pytest.mark.asyncio
async def test_abis4_sql_kept_with_force_sql():
    msg = "Ik ben alles kwijt, ik kan niet stoppen met spelen"
    early, ctx, _ = await _prep("em", "nl", msg, overrides={"has_temporal_filter": lambda m: True})
    assert early is None and ctx["_chat_meta"]["detresse"] is True
    assert ctx["_chat_meta"]["detresse_sql_skipped"] is False and len(SQL_CALLS) >= 1


# ── A bis-5 à A bis-8 : dédoublonnage et textes ──

@pytest.mark.parametrize("text,dup", [("Liga 14 14 se precisares.", False), ("Liga 1414", True),
                                      ("Liga 1414.", True), ("Liga para o 1414 ou vê icad.pt", True),
                                      ("Consulta icad.pt.", True), ("Ligue 21414 ou 14145.", False),
                                      ("Liga 1.414 agora", False)])
def test_abis5_short_number_pt(text, dup):
    assert cc.help_present(text, "em", "pt") is dup, text


@pytest.mark.parametrize("game,lang,text,dup", [
    ("em", "en", "GamCare propose un chat", False), ("em", "en", "See gamcare.org.uk", True),
    ("em", "en", "Call 0808 8020 133", True), ("em", "es", "FEJAR te ayuda", False),
    ("em", "es", "fejar.org", True), ("em", "de", "check-dein-spiel", False),
    ("em", "de", "check-dein-spiel.de", True), ("em", "de", "0800 1 37 27 00", True),
    ("em", "de", "0800 1 372 700", True), ("em", "nl", "Open over Gokken", False),
    ("em", "nl", "openovergokken.nl", True), ("loto", "fr", "Joueurs Info Service", False),
    ("loto", "fr", "joueurs-info-service.fr", True), ("em", "pt", "sicad", False)])
def test_abis6_domain_dedup(game, lang, text, dup):
    assert cc.help_present(text, game, lang) is dup, text


def test_abis7_abis8_texts():
    pt, de = cc.help_line("em", "pt"), cc.help_line("em", "de")
    assert "icad.pt" in pt and "sicad" not in pt and "www." not in pt and "1414" in pt
    assert "0800 1 37 27 00" in de and "0800 1 372 700" not in de
    assert cc._AIDE["de"][1] == "08001372700" and cc._AIDE["pt"][2] == "icad.pt"


@pytest.mark.parametrize("lang", LANGS)
def test_abis5_6_l3_pools_still_dedup(lang):
    """Les pools L3 (inchangés) gardent l'aide reconnue : A-L3 reste une sortie fixe (D083-7 (d))."""
    assert cc.help_present(_get_argent_response_em("J'ai perdu tout mon argent", lang), "em", lang)


# ── A bis-9 : tests complémentaires ──

@pytest.mark.asyncio
@pytest.mark.parametrize("block", [False, True])
async def test_abis9_strict_stream_single_log_and_help(block, caplog):
    ctx = _ctx("em", "pt", detresse=True, strict=True)
    with caplog.at_level(logging.INFO, logger="services.chat_pipeline_gemini"):
        if block:
            with patch("services.chat_pipeline_gemini._check_sql_number_hallucination", return_value="X"):
                events, _ = await _run_stream(ctx, list(BODY), "pt")
        else:
            events, _ = await _run_stream(ctx, list(BODY), "pt")
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("[DETRESSE]")]
    assert len(lines) == 1, lines
    delivered = "".join(e.get("chunk", "") for e in events)  # remplacement strict : texte dans l'événement final
    assert delivered.count(cc.help_line("em", "pt")) == 1


def test_abis9_insult_hits_parity():
    msgs = [t for _, t, _ in _repo_assertions()] + TRUE_INSULTS + ["so ein Mist bot"]
    assert len(msgs) == 95
    for m in msgs:
        strong, words = _insult_hits(m)
        assert (_detect_insulte(m) is not None) is (strong or bool(words)), m


@pytest.mark.parametrize("text,rest", [
    ("Je comprends ta frustration. Prenons le temps de regarder cela ensemble, calmement.",
     "Prenons le temps de regarder cela ensemble, calmement."),
    ("I understand your disappointment. Let us go through this together, step by step.",
     "Let us go through this together, step by step.")])
def test_abis9_empathy_long_rest_without_fact_removed(text, rest):
    """Épinglé : reste > 20 caractères sans fait -> la phrase d'ouverture est retirée."""
    assert cc.empathy_opening(text) == (rest, True, True)
