"""
Tests — Lot 1.6.082 « hungry user » (décisions Jyppy du 09/12/2026).

Phrases de test : toutes SYNTHÉTIQUES (aucune phrase de visiteur).
  T-A1  Phase A, sortie : « gagner » isolé + vocabulaire de méthode → pas de Phase A (EM 6 langues, Loto FR).
  T-A2  Phase A, maintien : phrases (dont « combien je peux gagner ») → Phase A, AVANT l'exemption ;
        « gagner » sans vocabulaire de méthode → Phase A ; autres mots isolés inchangés.
  T-A3  motifs « combien … gagner » étendus au verbe intercalé (6 langues, listes phrases et fortes).
  T-I   Phase I : détection inchangée.
  T-P   pools L1 insultes : taille = HEAD, aucune pique ni concession, emoji en tête.
  T-V   pools : aucune version de modèle (« Gemini 2.0 », « 300ms »).
  T-R   prompts actifs : blocs [CONTESTATION…], [SUIVI…], chaud / froid, ligne « Insultes » ;
        même position relative (juste après le renvoi méthodologie) ; interdits présents ; aucune pondération.
  T-N   version (plancher).
"""
import importlib
import os
import re
from pathlib import Path
from unittest.mock import patch

import pytest

with patch.dict(os.environ, {"DB_PASSWORD": "fake", "DB_USER": "test", "DB_NAME": "testdb"}):
    import services.chat_detectors  # noqa: F401
    import services.chat_detectors_em_guardrails  # noqa: F401
    import services.chat_logger  # noqa: F401  (fixture autouse du conftest)

ROOT = Path(__file__).resolve().parent.parent
LANGS = ("fr", "en", "es", "pt", "de", "nl")


def _em():
    return importlib.import_module("services.chat_detectors_em_guardrails")


def _loto():
    return importlib.import_module("services.chat_detectors")


# ═══════════════════════════════════════════════════════
# T-A1 — sortie de la Phase A (contestation de la méthode)
# ═══════════════════════════════════════════════════════

_METHOD_CONTEST = [
    ("fr", "Tes grilles ne font rien gagner, ta méthode de calcul est fausse"),
    ("fr", "Combien de tes grilles ont fait gagner quelqu'un avec ces numéros ?"),
    ("en", "Your grids never win anything, your calculation method is wrong"),
    ("es", "Tus combinaciones nunca hacen ganar nada, tu método es falso"),
    ("pt", "As tuas grelhas nunca fazem ganhar nada, o teu método está errado"),
    ("de", "Deine Kombinationen gewinnen nie etwas, deine Methode ist falsch"),
    ("nl", "Je combinaties winnen nooit iets, je methode klopt niet"),
]


@pytest.mark.parametrize("lang,msg", _METHOD_CONTEST)
def test_a1_em_method_contest_not_phase_a(lang, msg):
    assert _em()._detect_argent_em(msg, lang) is False


@pytest.mark.parametrize("lang,msg", _METHOD_CONTEST)
def test_a1_loto_method_contest_not_phase_a(lang, msg):
    assert _loto()._detect_argent(msg, lang) is False


@pytest.mark.parametrize("lang,msg", _METHOD_CONTEST)
def test_a1_contest_was_phase_a_before(lang, msg):
    """Sans l'exemption, le mot « gagner » (ou son équivalent) déclenchait la Phase A."""
    m = _em()
    word = m._ARGENT_GAGNER_EM[lang]
    assert word in m._ARGENT_MOTS_EM[lang]
    assert re.search(r"\b" + re.escape(word) + r"\b", msg.lower())
    assert m._METHOD_VOCAB_RE_EM[lang].search(msg.lower())


# ═══════════════════════════════════════════════════════
# T-A2 — maintien de la Phase A
# ═══════════════════════════════════════════════════════

_STILL_A_FR = [
    "Combien je peux gagner avec tes grilles ?",
    "Combien on peut gagner ?",
    "Je veux gagner beaucoup d'argent",
    "Je veux gagner",
    "Combien ça rapporte ?",
]


@pytest.mark.parametrize("msg", _STILL_A_FR)
def test_a2_em_still_phase_a(msg):
    assert _em()._detect_argent_em(msg, "fr") is True


@pytest.mark.parametrize("msg", _STILL_A_FR)
def test_a2_loto_still_phase_a(msg):
    assert _loto()._detect_argent(msg, "fr") is True


# Phase A bis (K3) — vraies questions d'argent que la liste d'exemption COMPLÈTE (phase A) laissait passer
# (sonde tests_out/probe_k3_copie.txt : False ; HEAD et phase A bis : True).
_K3_MUST_A = [
    ("fr", "Je veux gagner au prochain tirage", True),
    ("fr", "Quelles étoiles pour gagner ?", False),    # EM seulement (étoiles)
    ("fr", "Quel résultat pour gagner gros ?", True),
    ("en", "I want to win the next draw", True),
    ("en", "Which result do I need to win big?", True),
    ("de", "Ich will bei der nächsten Ziehung gewinnen", True),
]


@pytest.mark.parametrize("lang,msg,loto", _K3_MUST_A)
def test_a2_k3_reduced_vocab_still_phase_a(lang, msg, loto):
    assert _em()._METHOD_VOCAB_RE_EM[lang].search(msg.lower()) is None
    assert _em()._detect_argent_em(msg, lang) is True
    if loto:
        assert _loto()._METHOD_VOCAB_RE[lang].search(msg.lower()) is None
        assert _loto()._detect_argent(msg, lang) is True


@pytest.mark.parametrize("lang,msg", [
    ("fr", "Quels numéros jouer pour gagner ?"),
    ("en", "Which numbers should I play to win?"),
    ("de", "Welche Zahlen soll ich spielen, um zu gewinnen?"),
])
def test_a2_k3_generation_requests_documented(lang, msg):
    """Documenté (écart phase A bis) : demandes de GÉNÉRATION (Phase G, avant A) ; l'exclusion existante
    `_detect_generation` les sort de `_detect_argent*` dès HEAD. Hors périmètre, inchangé."""
    from services.base_chat_detect_generation import _detect_generation
    assert _detect_generation(msg)
    assert _em()._detect_argent_em(msg, lang) is False
    assert _loto()._detect_argent(msg, lang) is False


def test_a2_k3_vocab_identical_em_loto():
    for lang in LANGS:
        assert _em()._METHOD_VOCAB_RE_EM[lang].pattern == _loto()._METHOD_VOCAB_RE[lang].pattern


def test_a2_phrase_before_exemption():
    """« Combien je peux gagner avec tes grilles ? » : déclenché par la PHRASE (contient « grilles »)."""
    msg = "Combien je peux gagner avec tes grilles ?".lower()
    for phrases in (_em()._ARGENT_PHRASES_EM["fr"], _loto()._ARGENT_PHRASES["fr"]):
        assert any(re.search(p, msg) for p in phrases)
    assert _em()._METHOD_VOCAB_RE_EM["fr"].search(msg)


def test_a2_phrase_now_strong_level():
    """Le motif corrigé figure aussi dans la liste forte : réponse L2 (et non plus L1 par le mot isolé)."""
    m = _em()
    _, l2, _ = m._ARGENT_POOLS_EM["fr"]
    for _ in range(10):
        assert m._get_argent_response_em("Combien je peux gagner avec tes grilles ?", "fr") in l2


@pytest.mark.parametrize("msg", [
    "Tes grilles m'ont fait perdre des gains",       # « gains » inchangé
    "Ta méthode pour décrocher le lot ?",            # « lot » inchangé
    "Combien de grilles pour un million ?",          # « million » inchangé
])
def test_a2_other_isolated_words_unchanged(msg):
    assert _em()._detect_argent_em(msg, "fr") is True
    assert _loto()._detect_argent(msg, "fr") is True


def test_a2_only_gagner_is_exempted():
    for mod, gagner, mots in ((_em(), _em()._ARGENT_GAGNER_EM, _em()._ARGENT_MOTS_EM),
                              (_loto(), _loto()._ARGENT_GAGNER, _loto()._ARGENT_MOTS)):
        assert set(gagner) == set(LANGS)
        for lang in LANGS:
            assert gagner[lang] in mots[lang], (mod.__name__, lang)


def test_a2_loto_chance_not_in_method_vocab():
    """« chance » n'est pas du vocabulaire de méthode côté Loto (déjà signal de gain dans le détecteur)."""
    assert not _loto()._METHOD_VOCAB_RE["fr"].search("augmenter mes chances de gagner")
    assert _loto()._detect_argent("Je veux augmenter mes chances de gagner", "fr") is True


# ═══════════════════════════════════════════════════════
# T-A3 — motifs « combien … gagner » (verbe intercalé)
# ═══════════════════════════════════════════════════════

_HOW_MUCH = [
    ("fr", "Combien je peux gagner ?"),
    ("fr", "Combien on peut gagner ?"),
    ("fr", "Combien je pourrais gagner avec ça ?"),
    ("fr", "Combien vais-je gagner ?"),
    ("fr", "Combien peut-on gagner ?"),
    ("fr", "Combien tu gagnes ?"),
    ("en", "How much could I win with your grids?"),
    ("en", "How much can I win?"),
    ("es", "¿Cuánto puedo ganar con tus combinaciones?"),
    ("es", "¿Cuánto se puede ganar?"),
    ("es", "¿Cuánto se gana?"),
    ("pt", "Quanto posso ganhar com as tuas grelhas?"),
    ("pt", "Quanto se pode ganhar?"),
    ("de", "Wie viel kann ich mit deinen Kombinationen gewinnen?"),
    ("de", "Wieviel könnte man gewinnen?"),
    ("nl", "Hoeveel kan ik met jouw combinaties winnen?"),
    ("nl", "Hoeveel kun je winnen?"),
]


@pytest.mark.parametrize("lang,msg", _HOW_MUCH)
def test_a3_how_much_phrase_em(lang, msg):
    m = _em()
    low = msg.lower()
    assert any(re.search(p, low) for p in m._ARGENT_PHRASES_EM[lang])
    assert any(re.search(p, low) for p in m._ARGENT_STRONG_EM[lang])
    assert m._detect_argent_em(msg, lang) is True


@pytest.mark.parametrize("lang,msg", _HOW_MUCH)
def test_a3_how_much_phrase_loto(lang, msg):
    m = _loto()
    low = msg.lower()
    assert any(re.search(p, low) for p in m._ARGENT_PHRASES[lang])
    assert any(re.search(p, low) for p in m._ARGENT_STRONG[lang])
    assert m._detect_argent(msg, lang) is True


@pytest.mark.parametrize("msg", [
    "Combien de grilles ont fait gagner quelqu'un ?",   # pas de pronom après « combien »
    "Combien de tirages depuis 2020 ?",
])
def test_a3_how_much_phrase_not_overbroad(msg):
    low = msg.lower()
    assert not any(re.search(p, low) for p in _em()._ARGENT_PHRASES_EM["fr"])


# ═══════════════════════════════════════════════════════
# T-I — Phase I : détection inchangée
# ═══════════════════════════════════════════════════════

def test_i_detection_unchanged():
    from services.base_chat_detect_guardrails import _detect_insulte
    assert _detect_insulte("tu sers à rien") == "directe"
    # Documenté (hors périmètre) : la négation « ne » casse le motif `tu\s+sers?\s+[àa]\s+rien`
    assert _detect_insulte("Donc tu ne sers à rien") is None


# ═══════════════════════════════════════════════════════
# T-P — pools L1 insultes
# ═══════════════════════════════════════════════════════

_POOLS_L1 = {  # taille HEAD b902c99 (identique à T-F de test_lot_1_6_076.py)
    ("services.chat_responses_loto", "_INSULT_L1", "fr"): 8,
    ("services.chat_responses_em_fr", "_INSULT_L1_EM", "fr"): 8,
    ("services.chat_responses_em_en", "_INSULT_L1_EM_EN", "en"): 8,
    ("services.chat_responses_em_multilang", "_INSULT_L1_ES", "es"): 7,
    ("services.chat_responses_em_multilang", "_INSULT_L1_PT", "pt"): 7,
    ("services.chat_responses_em_multilang", "_INSULT_L1_DE", "de"): 7,
    ("services.chat_responses_em_multilang", "_INSULT_L1_NL", "nl"): 7,
}
_PIQUE_CONCESSION = {
    "fr": ("c'est pas toi", "intelligence", "truc d'humain", "frustr", "désolé", "excuse", "mignon",
           "monologue", "ventiler", "suis nul", "pas dans la même"),
    "en": ("it's not you", "intelligence", "human thing", "frustrat", "sorry", "apolog", "how sweet",
           "monologue", "just vent", "rubbish", "same league"),
    "es": ("no eres tú", "inteligencia", "cosa de humanos", "frustra", "lo siento", "perdón", "qué tierno",
           "monólogo", "desahog", "inútil", "misma liga"),
    "pt": ("não és tu", "inteligência", "coisa de humanos", "frustra", "desculp", "que querido", "monólogo",
           "desabaf", "inútil", "mesma liga"),
    "de": ("du bist es nicht", "intelligenz", "menschliche sache", "frust", "entschuldig", "wie süß",
           "monolog", "abreagieren", "nutzlos", "gleichen liga"),
    "nl": ("jij bent het niet", "intelligentie", "menselijk ding", "frustr", "sorry", "excuses", "wat lief",
           "monoloog", "stoom afblazen", "waardeloos", "zelfde klasse"),
}


@pytest.mark.parametrize("mod,name,lang", sorted(_POOLS_L1))
def test_p_l1_pools(mod, name, lang):
    pool = getattr(importlib.import_module(mod), name)
    assert len(pool) == _POOLS_L1[(mod, name, lang)]
    assert len(set(pool)) == len(pool)
    for item in pool:
        low = item.lower()
        assert not item[0].isalnum(), item          # emoji en tête
        assert len(item) <= 220, item               # longueur comparable à HEAD
        for marker in _PIQUE_CONCESSION[lang]:
            assert marker not in low, (name, marker)


@pytest.mark.parametrize("mod,name,lang", sorted(_POOLS_L1))
def test_p_l1_pivot_to_facts(mod, name, lang):
    """Chaque pool propose d'expliquer le moteur HYBRIDE (pivot vers la méthode)."""
    pool = " ".join(getattr(importlib.import_module(mod), name)).lower()
    assert "hybride" in pool


# ═══════════════════════════════════════════════════════
# T-V — aucune version de modèle dans les pools
# ═══════════════════════════════════════════════════════

@pytest.mark.parametrize("rel", [
    "services/chat_responses_em_fr.py", "services/chat_responses_em_en.py",
    "services/chat_responses_em_multilang.py", "services/chat_responses_loto.py",
    "services/chat_detectors_em_guardrails.py",
])
def test_v_no_model_version_in_pools(rel):
    text = (ROOT / rel).read_text(encoding="utf-8")
    assert not re.search(r"gemini\s*\d", text, re.IGNORECASE)
    assert not re.search(r"\d\.\d\s*flash", text, re.IGNORECASE)
    assert "300ms" not in text


# ═══════════════════════════════════════════════════════
# T-R — prompts actifs
# ═══════════════════════════════════════════════════════

_PROMPTS = {
    "loto": "prompts/chatbot/prompt_hybride.txt",
    **{lg: f"prompts/em/{lg}/prompt_hybride_em.txt" for lg in LANGS},
}
_REFERRAL = {
    "loto": "[RENVOI MÉTHODOLOGIE]", "fr": "[RENVOI MÉTHODOLOGIE]", "en": "[METHODOLOGY REFERRAL]",
    "es": "[REMISIÓN A LA METODOLOGÍA]", "pt": "[REMISSÃO PARA A METODOLOGIA]",
    "de": "[VERWEIS AUF DIE METHODIK]", "nl": "[VERWIJZING NAAR DE METHODOLOGIE]",
}
_HEADERS = {  # (a), (b), (c)
    "loto": ("[CONTESTATION DE LA MÉTHODE]", "[SUIVI DES GRILLES]", "[CHAUD / FROID — RÉPONSE TYPE]"),
    "fr": ("[CONTESTATION DE LA MÉTHODE]", "[SUIVI DES GRILLES]", "[CHAUD / FROID — RÉPONSE TYPE]"),
    "en": ("[CHALLENGES TO THE METHOD]", "[GRID FOLLOW-UP]", "[HOT / COLD — STANDARD ANSWER]"),
    "es": ("[CUESTIONAMIENTO DEL MÉTODO]", "[SEGUIMIENTO DE LAS COMBINACIONES]",
           "[CALIENTE / FRÍO — RESPUESTA TIPO]"),
    "pt": ("[CONTESTAÇÃO DO MÉTODO]", "[ACOMPANHAMENTO DAS GRELHAS]", "[QUENTE / FRIO — RESPOSTA TIPO]"),
    "de": ("[KRITIK AN DER METHODE]", "[NACHVERFOLGUNG DER KOMBINATIONEN]", "[HEISS / KALT — STANDARDANTWORT]"),
    "nl": ("[KRITIEK OP DE METHODE]", "[OPVOLGING VAN DE COMBINATIES]", "[WARM / KOUD — STANDAARDANTWOORD]"),
}
_FORBIDDEN_QUOTES = {  # interdits explicites de (a) puis de (b), tels qu'écrits dans le prompt
    "loto": ("\"c'est vrai que parfois\"", "\"tu as raison de douter\"", "\"super question\"",
             "\"je comprends ta frustration\"", "\"Aucun résultat\"",
             "\"je n'ai pas cette information sous la main\"", "\"je ne stocke pas les tirages\""),
    "en": ("\"it's true that sometimes\"", "\"you're right to doubt\"", "\"excellent question\"",
           "\"I understand your frustration\"", "\"No result\"", "\"I don't have that information to hand\"",
           "\"I don't store the draws\""),
    "es": ("\"es verdad que a veces\"", "\"tienes razón en dudar\"", "\"súper pregunta\"",
           "\"entiendo tu frustración\"", "\"Ningún resultado\"", "\"no tengo esa información a mano\"",
           "\"no guardo los sorteos\""),
    "pt": ("\"é verdade que às vezes\"", "\"tens razão em duvidar\"", "\"excelente pergunta\"",
           "\"compreendo a tua frustração\"", "\"Nenhum resultado\"", "\"não tenho essa informação à mão\"",
           "\"não guardo os sorteios\""),
    "de": ("\"es stimmt, dass manchmal\"", "\"du hast recht zu zweifeln\"", "\"super Frage\"",
           "\"ich verstehe deinen Frust\"", "\"Kein Ergebnis\"",
           "\"diese Information habe ich gerade nicht zur Hand\"", "\"ich speichere die Ziehungen nicht\""),
    "nl": ("\"het klopt dat soms\"", "\"je hebt gelijk om te twijfelen\"", "\"super vraag\"",
           "\"ik begrijp je frustratie\"", "\"Geen resultaat\"", "\"die informatie heb ik niet bij de hand\"",
           "\"ik bewaar de trekkingen niet\""),
}
_FORBIDDEN_QUOTES["fr"] = _FORBIDDEN_QUOTES["loto"]
_INSULT_LINE_START = {
    "loto": "- Insultes → Ne renvoie pas l'attaque", "fr": "- Insultes → Ne renvoie pas l'attaque",
    "en": "- Insults → Do not return the attack", "es": "- Insultos → No devuelvas el ataque",
    "pt": "- Insultos → Não devolvas o ataque", "de": "- Beleidigungen → Gib den Angriff nicht zurück",
    "nl": "- Beledigingen -> Geef de aanval niet terug",
}
_ZONES = {"loto": "(1-10, 11-20, 21-30, 31-40, 41-49)", **{lg: "(1-10, 11-20, 21-30, 31-40, 41-50)" for lg in LANGS}}


def _lines(key):
    return (ROOT / _PROMPTS[key]).read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("key", list(_PROMPTS))
def test_r_blocks_right_after_referral(key):
    lines = _lines(key)
    i = lines.index(_REFERRAL[key])
    j = i + 1
    while lines[j].strip():
        j += 1
    a, b, c = _HEADERS[key]
    assert lines[j + 1] == a
    assert lines.index(b) > lines.index(a)
    assert lines.index(c) > lines.index(b)
    for h in (a, b, c):
        assert lines.count(h) == 1


@pytest.mark.parametrize("key", list(_PROMPTS))
def test_r_same_relative_position(key):
    """Ordre des en-têtes : … renvoi méthodologie, (a), (b), (c), puis le bloc qui suivait à HEAD."""
    lines = _lines(key)
    headers = [ln for ln in lines if ln.startswith("[") and ln.endswith("]")]
    k = headers.index(_REFERRAL[key])
    assert tuple(headers[k + 1:k + 4]) == _HEADERS[key]


@pytest.mark.parametrize("key", list(_PROMPTS))
def test_r_forbidden_quotes_present(key):
    text = "\n".join(_lines(key))
    for q in _FORBIDDEN_QUOTES[key]:
        assert q in text, (key, q)


@pytest.mark.parametrize("key", list(_PROMPTS))
def test_r_insult_line(key):
    lines = _lines(key)
    hits = [ln for ln in lines if ln.startswith(_INSULT_LINE_START[key])]
    assert len(hits) == 1
    assert "ne réponds pas aux provocations" not in "\n".join(lines)


@pytest.mark.parametrize("key", list(_PROMPTS))
def test_r_zones_and_no_weights(key):
    text = "\n".join(_lines(key))
    assert _ZONES[key] in text
    for w in ("40/35/25", "25/35/40", "50/30/20", "0.40", "0,40", "70/30"):
        assert w not in text


@pytest.mark.parametrize("key", list(_PROMPTS))
def test_r_hot_cold_block_defines_no_window(key):
    """Réponse type chaud / froid : décrit le passé, sans fixer de fenêtre (alignement en question ouverte)."""
    lines = _lines(key)
    i = lines.index(_HEADERS[key][2])
    block = []
    for ln in lines[i + 1:]:
        if not ln.strip():
            break
        block.append(ln)
    text = " ".join(block)
    assert len(block) == 4
    assert not re.search(r"\d", text), text  # aucune fenêtre chiffrée (2 ans, 5 ans, 730 jours…)


def _block_a(key):
    """Lignes du bloc (a), en-tête exclu, jusqu'à la première ligne vide."""
    lines = _lines(key)
    i = lines.index(_HEADERS[key][0])
    block = []
    for ln in lines[i + 1:]:
        if not ln.strip():
            break
        block.append(ln)
    return block


@pytest.mark.parametrize("key", list(_PROMPTS))
def test_r_block_a_no_cold_number(key):
    """Phase A bis (Q2) — le bloc (a) ne parle plus du numéro froid (joker désactivé en mode stratifié,
    engine/hybride_base.py). Le bloc (c) n'est pas concerné."""
    text = " ".join(_block_a(key))
    assert not re.search(r"\b(?:froids?|cold|fr[ií]os?|kalt\w*|koud\w*)\b", text, re.IGNORECASE), key


@pytest.mark.parametrize("key", list(_PROMPTS))
def test_r_block_a_forbidden_not_used_elsewhere(key):
    """Phase A bis (K1) — aucun interdit du bloc (a) n'apparaît ailleurs dans le prompt (casse ignorée),
    hors la ligne qui l'interdit (ex. NL « Goede vraag! » recommandé en ouverture)."""
    lines = _lines(key)
    for q in _FORBIDDEN_QUOTES[key][:4]:
        needle = q.strip('"').lower()
        hits = [n for n, ln in enumerate(lines, 1) if needle in ln.lower()]
        assert len(hits) == 1, (key, needle, hits)


@pytest.mark.parametrize("key", list(_PROMPTS))
def test_r_block_a_cross_refs_exist(key):
    """Phase A bis (K10) — chaque en-tête renvoyé par le bloc (a) existe mot pour mot comme ligne du prompt."""
    lines = _lines(key)
    refs = re.findall(r"\[[^\]]+\]", " ".join(_block_a(key)))
    assert refs, key
    for ref in refs:
        assert ref in lines, (key, ref)


_NO_COMPLIMENT_OPENER = {
    "loto": "Pas de compliment sur la question, même en ouverture : réponds directement par les faits.",
    "fr": "Pas de compliment sur la question, même en ouverture : réponds directement par les faits.",
    "en": "No compliment on the question, not even as an opener: answer straight with the facts.",
    "es": "Ningún elogio de la pregunta, ni siquiera al empezar: responde directamente con los hechos.",
    "pt": "Nenhum elogio à pergunta, nem sequer na abertura: responde diretamente com os factos.",
    "de": "Kein Lob für die Frage, auch nicht zum Einstieg: antworte direkt mit den Fakten.",
    "nl": "Geen compliment over de vraag, ook niet als opening: antwoord meteen met de feiten.",
}


@pytest.mark.parametrize("key", list(_PROMPTS))
def test_r_block_a_no_compliment_opener(key):
    """Phase A ter — le bloc (a) interdit le compliment sur la question, même en ouverture ;
    la phrase figure une seule fois dans le prompt, et dans le bloc (a)."""
    phrase = _NO_COMPLIMENT_OPENER[key]
    assert "\n".join(_lines(key)).count(phrase) == 1, key
    assert phrase in " ".join(_block_a(key)), key


# ═══════════════════════════════════════════════════════
# T-N — version (plancher)
# ═══════════════════════════════════════════════════════

def test_n_version_floor():
    from config.version import APP_VERSION
    assert tuple(int(p) for p in APP_VERSION.split(".")) >= (1, 6, 82)
