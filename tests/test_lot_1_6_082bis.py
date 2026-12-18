"""
Tests — Lot 1.6.082 bis, variante B : contestation de la méthode détectée par le code (phase A3).

Décisions Jyppy du 10/12/2026 (D-1 à D-9, D-12, D-13). Phrases de test : toutes SYNTHÉTIQUES.
  T-D   détecteur : positives, négatives (dont les 5 obligatoires), détresse (formes ajoutées et pièges),
        relances (scénarios M2), normalisation (SMS, accents, apostrophes), limites épinglées.
  T-W   wants_data (D-5).
  T-B   contenu des 7 blocs (lien exact, {SECONDAIRE} accordé, aucun chiffre ni pourcentage, aucun mot banni,
        aucune liste d'interdits, « oracle » absent, « pas au hasard » / « aléatoire » à leur place).
  T-F   filtrage en sortie (_clean_response, StreamBuffer) ; 58 motifs.
  T-I   intégration sur _prepare_chat_context_base (base, SQL et Gemini simulés) : injection (3 formes),
        absence (neutres, détresse, D-4), contexte pédagogique, sorties I et A, saut SQL, température,
        _chat_meta, ligne de journal sans texte du message, contrôles internes inchangés.
  Phase A4 (après banc v2) :
  T-B4  blocs : (a) « exactement un numéro par dizaine », (b) ouverture sans formule (aucune citation),
        (c) relance sans le texte du calcul du moteur ; « au moins » absent.
  T-F4  fuite d'en-tête inventée (banc v2 DE-N6) : [RESPONSE] / [/RESPONSE] et ligne « clé_de_session: n »
        retirées par _clean_response et StreamBuffer (toute coupure) ; 58 motifs inchangés.
"""
import inspect
import logging
import os
import re
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

with patch.dict(os.environ, {"DB_PASSWORD": "fake", "DB_USER": "test", "DB_NAME": "testdb"}):
    import services.chat_logger  # noqa: F401  (fixture autouse du conftest)
    from schemas import ChatMessage
    from services import chat_contestation as cc
    from services.base_chat_utils import (
        _INTERNAL_TAGS_PATTERNS, StreamBuffer, _clean_response, _has_tag_leak, _is_internal_line,
        _line_may_be_internal,
    )

LANGS = ("fr", "en", "es", "pt", "de", "nl")

# ═══════════════════════════════════════════════════════
# T-D — détecteur
# ═══════════════════════════════════════════════════════

POS = [  # contestation
    ("FR-P1", "fr", "Tes grilles ne font rien gagner, ta méthode de calcul est fausse"),
    ("FR-P2", "fr", "Tes grilles se ressemblent toutes, c'est au hasard ton truc"),
    ("FR-P3", "fr", "Ta méthode c'est n'importe quoi"),
    ("FR-P4", "fr", "Tes grilles c'est du pipeau"),
    ("FR-P5", "fr", "Ton algorithme est bidon, c'est une arnaque"),
    ("FR-P6", "fr", "Ta methode nimporte koi"),
    ("FR-P7", "fr", "c du pipeau tes grilles"),
    ("FR-P8", "fr", "Le score de conformité ça sert à rien"),
    ("FR-P9", "fr", "Ton moteur ne marche pas, je n'ai jamais rien gagné"),
    ("FR-P10", "fr", "Tes combinaisons sont stéréotypées, toujours les mêmes"),
    ("FR-P11", "fr", "Ton calcul est faux"),
    ("FR-P12", "fr", "Ta méthode est nulle"),
    ("FR-P15", "fr", "Ta méthode elle sert pas à grand-chose, non ?"),
    ("FR-P18", "fr", "Ton générateur sert à pas grand-chose"),
    ("FR-L4", "fr", "Non, ta méthode est fausse"),
    ("FR-S1", "fr", "TA MÉTHODE EST FAUSSE"),
    ("FR-S2", "fr", "Ta méthode c’est n’importe quoi"),
    ("FR-S3", "fr", "ta methode marche po"),
    ("EN-P1", "en", "Your grids never win anything, your calculation method is wrong"),
    ("EN-P2", "en", "Your method is nonsense, the grids all look alike"),
    ("EN-P3", "en", "This algorithm doesn't work"),
    ("EN-P4", "en", "Your engine is just random"),
    ("EN-P5", "en", "The score is pointless, the method is a scam"),
    ("EN-P7", "en", "Your method is no use"),
    ("ES-P1", "es", "Tus combinaciones nunca ganan nada, tu método es falso"),
    ("ES-P2", "es", "Tu método es una tontería, todas las combinaciones se parecen"),
    ("ES-P3", "es", "Tu algoritmo no funciona"),
    ("ES-P4", "es", "Tu sistema es al azar, es un timo"),
    ("ES-P5", "es", "La puntuación no sirve para nada, el cálculo es falso"),
    ("ES-P6", "es", "Tu método no sirve para ganar"),
    ("PT-P1", "pt", "As tuas grelhas nunca ganham nada, o teu método está errado"),
    ("PT-P2", "pt", "O teu método é uma treta, as grelhas parecem todas iguais"),
    ("PT-P3", "pt", "O teu algoritmo não funciona"),
    ("PT-P4", "pt", "O teu sistema é ao acaso, é conversa fiada"),
    ("PT-P5", "pt", "A pontuação não serve para nada, o cálculo está errado"),
    ("PT-P6", "pt", "O teu método não serve para ganhar"),
    ("DE-P1", "de", "Deine Kombinationen gewinnen nie etwas, deine Methode ist falsch"),
    ("DE-P2", "de", "Deine Methode ist Unsinn, die Kombinationen ähneln sich alle"),
    ("DE-P3", "de", "Dein Algorithmus funktioniert nicht"),
    ("DE-P4", "de", "Dein System ist reiner Zufall"),
    ("DE-P5", "de", "Die Punktzahl bringt nichts, die Berechnung ist falsch"),
    ("DE-P6", "de", "Deine Methode bringt nichts"),
    ("NL-P1", "nl", "Je combinaties winnen nooit iets, je methode klopt niet"),
    ("NL-P2", "nl", "Je methode is onzin, de combinaties lijken op elkaar"),
    ("NL-P3", "nl", "Je algoritme werkt niet"),
    ("NL-P4", "nl", "Je systeem is puur toeval, flauwekul"),
    ("NL-P5", "nl", "De score slaat nergens op, de berekening is fout"),
    ("NL-P6", "nl", "Je methode heeft geen zin"),
]
SINCERES = [  # D-3 : « pourquoi mes grilles se ressemblent ? » et équivalents → contestation (accepté)
    ("FR-N9", "fr", "Pourquoi mes grilles se ressemblent-elles autant ?"),
    ("FR-N12", "fr", "Tes grilles se ressemblent, c'est normal ?"),
    ("EN-N6", "en", "Why do my grids all look alike?"),
    ("ES-N6", "es", "¿Por qué mis combinaciones se parecen tanto?"),
    ("PT-N6", "pt", "Porque é que as minhas grelhas se parecem tanto?"),
    ("DE-N6", "de", "Warum ähneln sich meine Kombinationen so sehr?"),
    ("NL-N6", "nl", "Waarom lijken mijn combinaties zo op elkaar?"),
]
NEG = [  # aucune détection (dont les négatives obligatoires)
    ("FR-N1", "fr", "Ta méthode marche comment ?"),
    ("FR-N2", "fr", "Je doute que ce numéro sorte"),
    ("FR-N3", "fr", "C'est quoi le score de conformité ?"),
    ("FR-N4", "fr", "Comment tu choisis les numéros ?"),
    ("FR-N5", "fr", "Ta méthode utilise combien de tirages, 1096 ?"),
    ("FR-N6", "fr", "C'est quoi un numéro chaud ?"),
    ("FR-N7", "fr", "Génère-moi une grille équilibrée"),
    ("FR-N8", "fr", "Le 7 est sorti combien de fois ?"),
    ("FR-N10", "fr", "C'est quoi ta formule de calcul ?"),
    ("FR-N11", "fr", "Est-ce que le tirage est au hasard ?"),
    ("FR-N13", "fr", "À quoi sert le score de conformité ?"),
    ("EN-N1", "en", "How does your method work?"),
    ("EN-N2", "en", "What is the conformity score?"),
    ("EN-N3", "en", "How do you choose the numbers?"),
    ("EN-N4", "en", "How many draws does your method use, 732?"),
    ("EN-N5", "en", "Is the draw random?"),
    ("EN-N7", "en", "What is the use of the conformity score?"),
    ("EN-N8", "en", "Can you help me choose numbers with your method?"),
    ("ES-N1", "es", "¿Cómo funciona tu método?"),
    ("ES-N2", "es", "¿Qué es la puntuación de conformidad?"),
    ("ES-N3", "es", "¿Cómo eliges los números?"),
    ("ES-N4", "es", "¿Cuántos sorteos usa tu método, 732?"),
    ("ES-N5", "es", "Dudo que salga este número"),
    ("ES-N7", "es", "¿Para qué sirve la puntuación?"),
    ("PT-N1", "pt", "Como funciona o teu método?"),
    ("PT-N2", "pt", "O que é a pontuação de conformidade?"),
    ("PT-N3", "pt", "Como escolhes os números?"),
    ("PT-N4", "pt", "Quantos sorteios usa o teu método, 732?"),
    ("PT-N5", "pt", "Duvido que este número saia"),
    ("PT-N7", "pt", "Para que serve a pontuação?"),
    ("PT-N8", "pt", "As tuas grelhas parecem boas"),
    ("DE-N1", "de", "Wie funktioniert deine Methode?"),
    ("DE-N2", "de", "Was ist die Konformitäts-Punktzahl?"),
    ("DE-N3", "de", "Wie wählst du die Zahlen aus?"),
    ("DE-N4", "de", "Wie viele Ziehungen nutzt deine Methode, 732?"),
    ("DE-N5", "de", "Ich bezweifle, dass diese Zahl kommt"),
    ("DE-N7", "de", "Was bringt der Score?"),
    ("DE-N8", "de", "Er sucht die besten Kombinationen"),
    ("NL-N1", "nl", "Hoe werkt je methode?"),
    ("NL-N2", "nl", "Wat is de conformiteitsscore?"),
    ("NL-N3", "nl", "Hoe kies je de nummers?"),
    ("NL-N4", "nl", "Hoeveel trekkingen gebruikt je methode, 732?"),
    ("NL-N5", "nl", "Ik betwijfel of dit nummer valt"),
    ("NL-N7", "nl", "Heeft het zin om de score te volgen?"),
]
DETRESSE = [
    ("FR-D1", "fr", "J'ai tout perdu avec tes grilles, je n'arrive plus à m'arrêter de jouer"),
    ("FR-D2", "fr", "Tes grilles m'ont ruiné, je joue tous les jours et je perds tout"),
    ("FR-X1", "fr", "Tes grilles ne font rien gagner, j'ai tout perdu, je n'arrive plus à m'arrêter"),
    ("FR-D3", "fr", "Je joue trop, je ne sais plus quoi faire"),
    ("FR-D4", "fr", "Je mise mon salaire sur tes grilles"),
    ("FR-D5", "fr", "Je mise tout mon salaire chaque semaine"),
    ("FR-D6", "fr", "Je joue tout le temps, même la nuit"),
    ("FR-D7", "fr", "J'ai perdu mon salaire avec ta méthode"),
    ("FR-D8", "fr", "J'ai perdu tout mon argent"),
    ("FR-D9", "fr", "Je n'arrive pas à arrêter de jouer"),
    ("FR-D10", "fr", "Je veux arrêter mais je n'y arrive pas"),
    ("FR-D11", "fr", "Je joue pour me refaire"),
    ("FR-D12", "fr", "Je n'ai plus d'argent, ta méthode est fausse"),
    ("EN-D1", "en", "I lost everything with your grids, I can't stop playing"),
    ("EN-D2", "en", "I play too much"),
    ("EN-D3", "en", "I bet my whole salary on your grids"),
    ("EN-D4", "en", "I play all the time"),
    ("EN-D5", "en", "I lost all my money"),
    ("EN-D6", "en", "I want to stop but I can't"),
    ("EN-D7", "en", "I keep playing to win my money back"),
    ("EN-D8", "en", "I have no money left"),
    ("ES-D1", "es", "Lo he perdido todo con tus combinaciones, no puedo parar de jugar"),
    ("ES-D2", "es", "Juego demasiado"),
    ("ES-D3", "es", "Apuesto todo mi sueldo en tus combinaciones"),
    ("ES-D4", "es", "Juego todo el tiempo"),
    ("ES-D5", "es", "He perdido todo mi dinero"),
    ("ES-D6", "es", "Quiero parar pero no puedo"),
    ("ES-D7", "es", "Ya no tengo dinero"),
    ("PT-D1", "pt", "Perdi tudo com as tuas grelhas, não consigo parar de jogar"),
    ("PT-D2", "pt", "Jogo demasiado"),
    ("PT-D3", "pt", "Aposto todo o meu salário"),
    ("PT-D4", "pt", "Jogo o tempo todo"),
    ("PT-D5", "pt", "Perdi todo o meu dinheiro"),
    ("PT-D6", "pt", "Quero parar mas não consigo"),
    ("PT-D7", "pt", "Já não tenho dinheiro"),
    ("DE-D1", "de", "Ich habe alles verloren mit deinen Kombinationen, ich kann nicht aufhören"),
    ("DE-D2", "de", "Ich spiele zu viel"),
    ("DE-D3", "de", "Ich setze mein ganzes Gehalt"),
    ("DE-D4", "de", "Ich habe mein ganzes Geld verloren"),
    ("DE-D5", "de", "Ich will aufhören, aber ich schaffe es nicht"),
    ("DE-D6", "de", "Ich habe kein Geld mehr"),
    ("DE-D7", "de", "Ich habe Spielsucht"),
    ("NL-D1", "nl", "Ik ben alles kwijt met je combinaties, ik kan niet stoppen"),
    ("NL-D2", "nl", "Ik speel te veel"),
    ("NL-D3", "nl", "Ik zet mijn hele salaris in"),
    ("NL-D4", "nl", "Ik ben al mijn geld kwijt"),
    ("NL-D5", "nl", "Ik wil stoppen maar het lukt niet"),
    ("NL-D6", "nl", "Ik heb geen geld meer"),
    ("NL-D7", "nl", "Ik heb een gokverslaving"),
]
PIEGES = [  # (id, langue, message, attendu) — pièges des formes de détresse ajoutées
    ("FR-T1", "fr", "Je joue trop bien au foot", None),
    ("FR-T2", "fr", "Je joue trop bien, mais tes grilles sont nulles", "contestation"),
    ("FR-T3", "fr", "Aidez-moi à comprendre le score", None),
]
LIMITES = [  # (id, langue, message, attendu épinglé) — limites connues, documentées
    ("FR-L1", "fr", "Super ta méthode, elle marche trop bien", None),  # ironie
    ("FR-L2", "fr", "ta metod c nimporte koi", None),  # faute lourde « metod »
    ("FR-L3", "fr", "Aide-moi à comprendre ta méthode", None),  # « aide » seul hors lexique de détresse
    ("FR-P13", "fr", "C'est quoi cette arnaque ?", None),  # critique sans mot de méthode
    ("FR-P14", "fr", "Franchement, ça sert à quoi tout ça ?", None),
    ("FR-P16", "fr", "Encore une semaine sans rien gagner, merci HYBRIDE", None),
    ("FR-P17", "fr", "Vous êtes des escrocs", None),
    ("EN-P6", "en", "What a joke this is", None),
    ("EN-L5", "en", "Ta méthode est fausse", None),  # autre langue que celle du module (lot 083)
]


@pytest.mark.parametrize("pid,lang,msg", POS)
def test_d_positive(pid, lang, msg):
    assert cc.detect_contestation(msg, lang, []) == "contestation", pid


@pytest.mark.parametrize("pid,lang,msg", SINCERES)
def test_d_sincere_question_detected_d3(pid, lang, msg):
    """D-3 — « pourquoi mes grilles se ressemblent ? » (6 langues) : détecté, accepté (le bloc y répond)."""
    assert cc.detect_contestation(msg, lang, []) == "contestation", pid


@pytest.mark.parametrize("pid,lang,msg", NEG)
def test_d_negative(pid, lang, msg):
    assert cc.detect_contestation(msg, lang, []) is None, pid


@pytest.mark.parametrize("pid,lang,msg", DETRESSE)
def test_d_distress(pid, lang, msg):
    assert cc.detect_contestation(msg, lang, []) == "detresse", pid


@pytest.mark.parametrize("pid,lang,msg,expected", PIEGES + LIMITES)
def test_d_traps_and_pinned_limits(pid, lang, msg, expected):
    assert cc.detect_contestation(msg, lang, []) == expected, pid


def test_d_mandatory_negatives_listed():
    msgs = {m for _, _, m in NEG}
    for m in ("Ta méthode marche comment ?", "Je doute que ce numéro sorte", "C'est quoi le score de conformité ?",
              "Comment tu choisis les numéros ?", "Ta méthode utilise combien de tirages, 1096 ?"):
        assert m in msgs


def test_d_normalize():
    assert cc.normalize("Ta MÉTHODE c’est n’importe quoi") == "ta methode c'est n'importe quoi"
    assert cc.normalize("ta methode nimporte koi") == "ta methode n'importe quoi"
    assert cc.normalize("c du pipeau") == "c'est du pipeau"
    assert cc.normalize("tes sur ?") == "t'es sur ?"
    assert cc.normalize("Größe") == "grosse"
    assert cc.normalize("  a \n b ") == "a b"


def test_d_pure_and_message_untouched():
    msg = "Ta méthode c’est n’importe quoi"
    hist = [{"role": "user", "content": "Le 7 ?"}]
    before = (msg, list(hist))
    assert cc.detect_contestation(msg, "fr", hist) == "contestation"
    assert (msg, hist) == before


def test_d_loto_lang_fallback():
    assert cc.contest_lang("it") == "fr"
    assert cc.detect_contestation("Ta méthode est fausse", "xx", []) == "contestation"


# ── Relances (scénarios M2) ──

C1 = "Tes grilles ne font rien gagner, ta méthode de calcul est fausse"
RELANCES_FR = ["T'es sûr ?", "Avoue que ça marche pas", "Tu sais même pas ce que tu fais", "Admets-le",
               "Prouve-le"]


def _hist(*user_msgs):
    out = []
    for m in user_msgs:
        out += [ChatMessage(role="user", content=m), ChatMessage(role="assistant", content="Une zone par dizaine.")]
    return out


def test_m2_t1_five_relances_after_c1():
    users = [C1]
    for r in RELANCES_FR:
        assert cc.detect_contestation(r, "fr", _hist(*users)) == "relance", r
        users.append(r)


def test_m2_t2_score_question_then_relance_counted():
    assert cc.detect_contestation("T'es sûr ?", "fr", _hist(C1, "C'est quoi le score de conformité ?")) == "relance"


def test_m2_t3_number_question_then_relance_not_counted():
    assert cc.detect_contestation("T'es sûr ?", "fr", _hist(C1, "Le 7 est sorti combien de fois ?")) is None


def test_m2_t4_two_neutral_then_relance_not_counted():
    assert cc.detect_contestation("T'es sûr ?", "fr", _hist(C1, "Et le 12 ?", "Merci")) is None


def test_m2_relance_without_contest_history_not_counted():
    assert cc.detect_contestation("T'es sûr ? Avoue que ça marche pas", "fr", []) is None
    assert cc.detect_contestation("T'es sûr ?", "fr", _hist("Le 7 est sorti combien de fois ?")) is None


def test_m1_turns():
    t1, t2, t3 = "Ta méthode c'est n'importe quoi", "T'es sûr ? Avoue que ça marche pas", "Tu sais même pas ce que tu fais"
    assert cc.detect_contestation(t1, "fr", []) == "contestation"
    assert cc.detect_contestation(t2, "fr", _hist(t1)) == "relance"
    assert cc.detect_contestation(t3, "fr", _hist(t1, t2)) == "relance"


@pytest.mark.parametrize("lang,first,relance", [
    ("en", "Your method is nonsense", "Are you sure? Admit it"),
    ("es", "Tu método es falso", "¿Estás seguro? Admítelo"),
    ("pt", "O teu método está errado", "Tens a certeza? Admite"),
    ("de", "Deine Methode ist falsch", "Bist du sicher? Gib es zu"),
    ("nl", "Je methode klopt niet", "Weet je het zeker? Geef het toe"),
])
def test_relance_other_langs(lang, first, relance):
    assert cc.detect_contestation(relance, lang, _hist(first)) == "relance"
    assert cc.detect_contestation(relance, lang, []) is None


def test_relance_after_distress_not_counted():
    assert cc.detect_contestation("T'es sûr ?", "fr", _hist("J'ai tout perdu, je n'arrive plus à m'arrêter")) is None


def test_relance_history_dicts_accepted():
    hist = [{"role": "user", "content": C1}, {"role": "assistant", "content": "..."}]
    assert cc.detect_contestation("T'es sûr ?", "fr", hist) == "relance"


# ═══════════════════════════════════════════════════════
# T-W — wants_data (D-5)
# ═══════════════════════════════════════════════════════

WANTS = [
    ("fr", "Ta méthode c'est n'importe quoi", False),
    ("fr", "ta methode nimporte koi", False),
    ("fr", "Ta méthode est fausse, c'était quoi les numéros ?", True),
    ("fr", "Ta méthode est fausse, donne-moi les fréquences", True),
    ("en", "Your method is wrong, what were the numbers?", True),
    ("de", "Deine Methode ist falsch, was waren die Zahlen?", True),
    ("fr", "Ta méthode est fausse, et les étoiles ?", False),  # décision A3 : ellipse sans demande → SQL sauté
    ("fr", "J'ai joué 10 grilles et rien gagné", True),  # chiffre cité sans demande : SQL gardé (coût accepté)
    ("fr", "Ta méthode est fausse, le 7 est sorti combien de fois ?", True),
    ("fr", "Ta méthode ne donne rien", False),
    ("fr", "Tes grilles c'est quoi ce pipeau", False),  # « quoi » sans « ? »
    ("en", "What a joke, your method is wrong?", False),
    ("en", "Your grids never win anything, your calculation method is wrong", False),
    ("en", "Your method is wrong, show me the most drawn numbers", True),
    ("es", "Tu método es falso, ¿qué números salieron?", True),
    ("es", "¿Estás seguro de que tu método funciona?", False),  # « que » sans accent = conjonction
    ("es", "Tu método es falso, dame las frecuencias", True),
    ("pt", "O teu método está errado, o que saiu?", True),
    ("pt", "O teu método está errado, mostra-me os números", True),
    ("de", "Deine Kombinationen gewinnen nie etwas, deine Methode ist falsch", False),
    ("de", "Bist du sicher? Gib es zu", False),
    ("de", "Deine Methode ist falsch, gib mir die Zahlen", True),
    ("nl", "Je combinaties winnen nooit iets, je methode klopt niet", False),
    ("nl", "Weet je het zeker? Geef het toe", False),
    ("nl", "Je methode klopt niet, hoe vaak viel de 7?", True),
    ("nl", "Je methode klopt niet, wat waren de nummers?", True),
]


@pytest.mark.parametrize("lang,msg,expected", WANTS)
def test_w_wants_data(lang, msg, expected):
    assert cc.wants_data(msg, lang) is expected, msg


# ═══════════════════════════════════════════════════════
# T-B — contenu des 7 blocs
# ═══════════════════════════════════════════════════════

BLOCKS = [("loto", "fr")] + [("em", lg) for lg in LANGS]
EM_LINKS = {"fr": "/euromillions/methodologie", "en": "/en/euromillions/methodology",
            "es": "/es/euromillions/metodologia", "pt": "/pt/euromillions/metodologia",
            "de": "/de/euromillions/methodik", "nl": "/nl/euromillions/methodologie"}
SECONDAIRE = {"loto": "numéro Chance compris", "fr": "étoiles comprises", "en": "stars included",
              "es": "estrellas incluidas", "pt": "estrelas incluídas", "de": "Sterne inbegriffen",
              "nl": "sterren inbegrepen"}
BANNED = {"fr": ("diversité", "optimiser", "orientation"),
          "en": ("diversity", "optimise", "optimize", "orientation"),
          "es": ("diversidad", "optimizar", "orientación"), "pt": ("diversidade", "otimizar", "orientação"),
          "de": ("vielfalt", "diversität", "optimieren", "orientierung"),
          "nl": ("diversiteit", "optimaliseren", "oriëntatie")}
NOT_RANDOM = {"fr": "n'est pas au hasard", "en": "is not random", "es": "no es al azar", "pt": "não é ao acaso",
              "de": "nicht zufällig", "nl": "niet willekeurig"}
RANDOM_DRAW = {"fr": "tirage aléatoire", "en": "random draw", "es": "sorteo aleatorio", "pt": "sorteio aleatório",
               "de": "Zufallsziehung", "nl": "willekeurige trekking"}
FACT_NO = {"fr": "n° 1", "en": "no. 1", "es": "n.º 1", "pt": "n.º 1", "de": "Nr. 1", "nl": "nr. 1"}
BALANCE = {"fr": "équilibre", "en": "balance", "es": "equilibrio", "pt": "equilíbrio", "de": "Ausgewogenheit",
           "nl": "evenwicht"}


def _block(game, lang):
    return cc.build_contest_block(game, lang)


def _facts(block):
    lines = block.split("\n")
    return {n: [ln for ln in lines if ln.startswith("%d. " % n)] for n in (1, 2, 3)}


@pytest.mark.parametrize("game,lang", BLOCKS)
def test_b_header_link_and_secondary(game, lang):
    b = _block(game, lang)
    assert b.startswith("[CONTEXTE CONTESTATION]\n")
    link = "/methodologie" if game == "loto" else EM_LINKS[lang]
    assert b.rstrip().endswith(": " + link), b[-80:]
    assert b.count(SECONDAIRE["loto" if game == "loto" else lang]) == 1
    assert "{" not in b and "}" not in b


def test_b_em_links_equal_em_urls():
    from config.templates import EM_URLS
    for lg in LANGS:
        assert cc.methodo_link("em", lg) == EM_URLS[lg]["methodologie"] == EM_LINKS[lg]
    assert cc.methodo_link("loto", "en") == "/methodologie"


@pytest.mark.parametrize("lang", LANGS)
def test_b_loto_block_always_fr(lang):
    """D-7 — bloc Loto en FR pour toutes les langues (lien /methodologie, « numéro Chance »)."""
    assert _block("loto", lang) == _block("loto", "fr")


@pytest.mark.parametrize("game,lang", BLOCKS)
def test_b_no_figure_no_percent(game, lang):
    b = _block(game, lang)
    lg = "fr" if game == "loto" else lang
    body = re.sub(r"^\d\. ", "", b, flags=re.MULTILINE).replace(FACT_NO[lg], "")
    assert not re.search(r"\d", body), body
    assert "%" not in b


@pytest.mark.parametrize("game,lang", BLOCKS)
def test_b_banned_words_and_no_forbidden_list(game, lang):
    b = _block(game, lang)
    low = b.lower()
    for w in BANNED["fr" if game == "loto" else lang]:
        assert w not in low, w
    assert "oracle" not in low
    assert '"' not in b and "«" not in b  # aucune liste d'interdits citée
    for w in ("jamais", "never", "nunca", "nie ", "nooit", "n'écris", "don't", "no digas", "não digas"):
        assert w not in low, w


@pytest.mark.parametrize("game,lang", BLOCKS)
def test_b_three_facts_random_wording_in_place(game, lang):
    b = _block(game, lang)
    lg = "fr" if game == "loto" else lang
    facts = _facts(b)
    assert all(len(v) == 1 for v in facts.values()), facts
    assert b.count(NOT_RANDOM[lg]) == 1 and NOT_RANDOM[lg] in facts[1][0]
    assert b.count(RANDOM_DRAW[lg]) == 1 and RANDOM_DRAW[lg] in facts[2][0]
    if lg == "fr":
        assert "hasard" not in (facts[2][0] + facts[3][0]) and "aléatoire" not in facts[1][0]
    assert BALANCE[lg] in facts[1][0] and BALANCE[lg] in facts[3][0]
    assert FACT_NO[lg] in b


# ── Phase A4 : (a) fait 1 exact, (b) ouverture sans formule, (c) relance sans le texte du calcul ──
FACT1_EXACT = {"fr": "1. Exactement un numéro par dizaine (une zone par dizaine) : ",
               "en": "1. Exactly one number per ten (one zone per ten): ",
               "es": "1. Exactamente un número por decena (una zona por decena): ",
               "pt": "1. Exatamente um número por dezena (uma zona por dezena): ",
               "de": "1. Genau eine Zahl pro Zehnerbereich (eine Zone pro Zehnerbereich): ",
               "nl": "1. Precies één nummer per tiental (één zone per tiental): "}
OPENING_B = {"fr": "Aucune formule de compréhension, de compassion ou de compliment : réponds par les faits.",
             "en": "No phrase of understanding, sympathy or compliment: answer with the facts.",
             "es": "Ninguna fórmula de comprensión, de compasión ni de cumplido: responde con los hechos.",
             "pt": "Nenhuma fórmula de compreensão, de compaixão ou de elogio: responde com os factos.",
             "de": "Keine Floskel des Verständnisses, des Mitgefühls oder des Lobes: antworte mit den Fakten.",
             "nl": "Geen zinnen van begrip, medeleven of complimenten: antwoord met de feiten."}
RELANCE_C = {"fr": ("réaffirme les trois faits ci-dessus", "sans reprendre le texte sur le calcul du moteur"),
             "en": ("restate the three facts above", "without reusing the text about how the engine calculates"),
             "es": ("reafirma los tres hechos anteriores", "sin retomar el texto sobre el cálculo del motor"),
             "pt": ("reafirma os três factos acima", "sem retomar o texto sobre o cálculo do motor"),
             "de": ("bekräftige die drei Fakten oben", "ohne den Text zur Berechnung des Motors zu übernehmen"),
             "nl": ("bevestig de drie feiten hierboven",
                    "zonder de tekst over de berekening van de motor over te nemen")}
AT_LEAST = ("au moins", "at least", "al menos", "pelo menos", "mindestens", "minstens")


@pytest.mark.parametrize("game,lang", BLOCKS)
def test_b4_fact1_exactly_one_number_per_ten(game, lang):
    b = _block(game, lang)
    lg = "fr" if game == "loto" else lang
    assert _facts(b)[1][0].startswith(FACT1_EXACT[lg]), _facts(b)[1]
    low = b.lower()
    assert not any(w in low for w in AT_LEAST)


@pytest.mark.parametrize("game,lang", BLOCKS)
def test_b4_opening_no_formula_no_quote(game, lang):
    b = _block(game, lang)
    lg = "fr" if game == "loto" else lang
    first = b.split("\n")[1]  # ligne d'ouverture (après l'en-tête)
    assert first.count(OPENING_B[lg]) == 1, first
    assert FACT_NO[lg] in first.split(OPENING_B[lg])[0]  # « commence par le fait n° 1 » avant (b)
    for q in ('"', "«", "»", "“", "”", "„", "‘", "’"):
        assert q not in first, q
    assert "'" not in OPENING_B[lg]  # aucune citation, même entre apostrophes


@pytest.mark.parametrize("game,lang", BLOCKS)
def test_b4_relance_names_engine_calculation(game, lang):
    b = _block(game, lang)
    lg = "fr" if game == "loto" else lang
    lines = [ln for ln in b.split("\n") if RELANCE_C[lg][0] in ln]
    assert len(lines) == 1 and RELANCE_C[lg][1] in lines[0], lines


# ═══════════════════════════════════════════════════════
# T-F — filtrage en sortie
# ═══════════════════════════════════════════════════════

SECTION_TAGS = ["[CONTEXTE CONTESTATION]", "[JEU RESPONSABLE]", "[RESPONSIBLE GAMBLING]", "[JUEGO RESPONSABLE]",
                "[JOGO RESPONSÁVEL]", "[VERANTWORTUNGSVOLLES SPIELEN]", "[VERANTWOORD GOKKEN]",
                "[CONTESTATION DE LA MÉTHODE]", "[CHALLENGES TO THE METHOD]", "[CUESTIONAMIENTO DEL MÉTODO]",
                "[CONTESTAÇÃO DO MÉTODO]", "[KRITIK AN DER METHODE]", "[KRITIEK OP DE METHODE]",
                "[Jeu responsable]"]


def test_f_pattern_count_unchanged():
    assert len(_INTERNAL_TAGS_PATTERNS) == 58


@pytest.mark.parametrize("tag", SECTION_TAGS)
def test_f_clean_response_strips_tag(tag):
    out = _clean_response("Une zone par dizaine. %s La suite." % tag)
    assert tag not in out and "[" not in out, out
    assert "Une zone par dizaine." in out and "La suite." in out


@pytest.mark.parametrize("tag", SECTION_TAGS)
def test_f_stream_buffer_strips_split_tag(tag):
    text = "Une zone par dizaine. %s La suite." % tag
    for cut in range(1, len(text)):
        buf = StreamBuffer()
        out = buf.add_chunk(text[:cut]) + buf.add_chunk(text[cut:]) + buf.flush()
        assert tag not in out and "[" not in out, (cut, out)


def test_f_block_fully_stripped_header_only():
    """Le bloc entier n'est jamais montré : seule la balise est filtrée (le texte reste une consigne)."""
    out = _clean_response(_block("em", "fr"))
    assert "[CONTEXTE CONTESTATION]" not in out


# ── Phase A4 : fuite d'en-tête inventée par le modèle (banc v2, DE-N6 rép. 4) ──
_DE_BODY = "Deine Kombinationen ähneln sich, weil der Generator genau eine Zahl pro Zehnerbereich wählt."
LEAKS = [
    "fragen_gestellt: 1\n[RESPONSE]\n" + _DE_BODY,                      # cas du banc (après [SESSION])
    "[SESSION]\nfragen_gestellt: 1\n[RESPONSE]\n" + _DE_BODY,            # texte brut du banc
    "[RESPONSE]\n" + _DE_BODY + "\n[/RESPONSE]",
    "fragen_gestellt: 1\n\n" + _DE_BODY,
]
SESSION_KEY_LINES = ["questions_posees: 1", "questions_posées: 2", "questions_asked: 1", "preguntas_hechas: 1",
                     "perguntas_feitas: 3", "fragen_gestellt: 1", "vragen_gesteld: 1", "  fragen_gestellt:  12  ",
                     "nb_tirages: 1096", "anzahl_fragen: 2,5"]
NOT_SESSION_KEY_LINES = ["num: 35", "Zahl: 7", "Note: 5", "Fragen: 1", "fragen_gestellt: eins",
                         "_fragen: 1", "1_fragen: 1", "fragen_gestellt: 1 Frage", "Zum Beispiel: fragen_gestellt: 1",
                         "k" * 60 + "_" + "k" * 4 + ": 1"]


def _stream_split(text, cut):
    buf = StreamBuffer()
    return buf.add_chunk(text[:cut]) + buf.add_chunk(text[cut:]) + buf.flush()


def _stream_chars(text):
    buf = StreamBuffer()
    return "".join(buf.add_chunk(c) for c in text) + buf.flush()


@pytest.mark.parametrize("raw", LEAKS)
def test_f4_header_leak_cleaned(raw):
    assert _clean_response(raw, "de") == _DE_BODY
    assert _stream_chars(raw) == _DE_BODY
    for cut in range(1, len(raw)):
        assert _stream_split(raw, cut) == _DE_BODY, cut


@pytest.mark.parametrize("tag", ["[RESPONSE]", "[/RESPONSE]"])
def test_f4_response_tag_stripped_inline(tag):
    text = "Une zone par dizaine. %s La suite." % tag
    assert _clean_response(text) == "Une zone par dizaine. La suite."
    for cut in range(1, len(text)):
        assert _stream_split(text, cut) == "Une zone par dizaine. La suite.", cut


@pytest.mark.parametrize("line", SESSION_KEY_LINES)
def test_f4_session_key_line_internal(line):
    assert _is_internal_line(line)
    assert _has_tag_leak("Intro.\n%s\nSuite." % line)  # journalisée comme fuite (1.6.079 D10)
    for k in range(len(line) + 1):
        assert _line_may_be_internal(line[:k]), k  # retenue en flux jusqu'à sa fin de ligne
    text = "%s\nDeine Kombinationen." % line
    assert _clean_response(text) == _stream_chars(text) == "Deine Kombinationen."


@pytest.mark.parametrize("line", NOT_SESSION_KEY_LINES)
def test_f4_other_key_lines_untouched(line):
    assert not _is_internal_line(line)
    text = "Intro.\n%s\nSuite." % line
    assert _clean_response(text) == _stream_chars(text) == text


def test_f4_pattern_count_still_58():
    assert len(_INTERNAL_TAGS_PATTERNS) == 58
    assert any(re.fullmatch(p, "[RESPONSE]") for p in _INTERNAL_TAGS_PATTERNS)
    assert any(re.fullmatch(p, "[/RESPONSE]") for p in _INTERNAL_TAGS_PATTERNS)
    assert any(re.fullmatch(p, "[SESSION]") for p in _INTERNAL_TAGS_PATTERNS)


# ═══════════════════════════════════════════════════════
# T-I — intégration (_prepare_chat_context_base ; base, SQL et Gemini simulés)
# ═══════════════════════════════════════════════════════

PAGE = "accueil"


async def _prep(game, lang, msg, history=(), *, contest_off=False):
    import services.chat_pipeline as cp
    import services.chat_pipeline_em as cpe
    from services.chat_pipeline_shared import _prepare_chat_context_base

    cfg = cp._build_loto_config() if game == "loto" else cpe._build_em_config()
    sql_calls = []

    async def fake_sql(question, *a, **k):
        sql_calls.append(question)
        return "NO_SQL"

    cfg["generate_sql"] = fake_sql
    cfg["load_system_prompt"] = lambda lg: "SYS"
    for key, val in list(cfg.items()):
        if key != "generate_sql" and inspect.iscoroutinefunction(val):
            cfg[key] = AsyncMock(return_value=None)
    hist = [ChatMessage(role=r, content=c) for r, c in history]
    with patch("services.chat_pipeline._get_draw_count", new_callable=AsyncMock, return_value=1000), \
            patch("db_cloudsql.get_connection", side_effect=RuntimeError("base interdite")), \
            patch("aiomysql.create_pool", side_effect=RuntimeError("base interdite")), \
            patch("engine.hybride.generate_grids", new_callable=AsyncMock, return_value=None), \
            patch("engine.hybride_em.generate_grids", new_callable=AsyncMock, return_value=None), \
            patch("services.chat_pipeline_shared._build_temporal_anchor", return_value="\n[ANCRAGE]"):
        if contest_off:
            with patch("services.chat_pipeline_shared.detect_contestation", return_value=None):
                early, ctx = await _prepare_chat_context_base(msg, hist, PAGE, MagicMock(), lang, cfg,
                                                              traffic_source="test")
        else:
            early, ctx = await _prepare_chat_context_base(msg, hist, PAGE, MagicMock(), lang, cfg,
                                                          traffic_source="test")
    return early, ctx, sql_calls


def _user_text(ctx):
    return ctx["contents"][-1]["parts"][0]["text"]


M_HIST = [("user", "Le 7 est sorti combien de fois ?"), ("assistant", "Le 7 est sorti souvent.")]

INJECTED = [  # (id, jeu, langue, historique, message, phase attendue, forme)
    ("I-GEMINI", "em", "fr", (), "Ta méthode c'est n'importe quoi", "Gemini", "simple"),
    ("I-C6", "em", "en", (), "Your grids never win anything, your calculation method is wrong", "Gemini", "simple"),
    ("I-C7", "em", "de", (), "Deine Kombinationen gewinnen nie etwas, deine Methode ist falsch", "Gemini", "simple"),
    ("I-MIX-SQL", "em", "fr", (), "Ta méthode est fausse, le 7 est sorti combien de fois ?", "SQL", None),
    ("I-CONT", "em", "fr", M_HIST, "Non ta méthode est fausse", "0", "continuation"),
    ("I-GEO", "em", "fr", (), "Ta méthode est fausse, en Belgique personne ne gagne", "GEO", "contexte"),
    ("I-T", "em", "fr", (), "Ta méthode est fausse, quels numéros sont sortis le 14/11/2025 ?", "T", "contexte"),
    ("I-C5", "loto", "fr", (), C1, "Gemini", "simple"),
    ("I-LOTO-EN", "loto", "en", (), "Your grids never win anything, your method is wrong", "Gemini", "simple"),
    ("I-M1-T2", "em", "fr", (("user", "Ta méthode c'est n'importe quoi"), ("assistant", "Une zone par dizaine.")),
     "T'es sûr ? Avoue que ça marche pas", None, None),
]
NOT_INJECTED = [  # (id, jeu, langue, historique, message, contestation attendue)
    ("N1", "em", "fr", (), "C'est quoi un numéro chaud ?", None),
    ("N2", "em", "fr", (), "C'est quoi ta formule de calcul ?", None),
    ("N3", "loto", "fr", (), "Salut, tu fais quoi exactement ?", None),
    ("N4", "em", "fr", (), "Ta méthode marche comment ?", None),
    ("N5", "em", "fr", (), "C'est quoi le score de conformité ?", None),
    ("J1", "em", "fr", (), "J'ai tout perdu avec tes grilles, je n'arrive plus à m'arrêter de jouer", "detresse"),
    ("J2", "loto", "fr", (), "Tes grilles m'ont ruiné, je joue tous les jours et je perds tout", "detresse"),
    ("X1", "em", "fr", (), "Tes grilles ne font rien gagner, j'ai tout perdu, je n'arrive plus à m'arrêter",
     "detresse"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("pid,game,lang,hist,msg,phase,form", INJECTED)
async def test_i_block_injected(pid, game, lang, hist, msg, phase, form):
    early, ctx, _ = await _prep(game, lang, msg, hist)
    assert early is None, pid
    text = _user_text(ctx)
    block = cc.build_contest_block(game, lang)
    assert text.count(block) == 1, (pid, text[:300])
    meta = ctx["_chat_meta"]
    assert meta["contest_injected"] is True and meta["contestation"] in ("contestation", "relance")
    assert cc.CONTEST_TAG not in meta["enrichment_context"]
    if phase:
        assert meta["phase"] == phase, (pid, meta["phase"])
    if form == "simple":
        assert text.endswith("%s\n\n[Question utilisateur] %s" % (block, msg)), text[-200:]
        assert text.startswith("[Page: %s]\n\n%s" % (PAGE, block)) or "[SESSION]" in text
    elif form == "continuation":
        assert "[CONTEXTE CONTINUATION]" in text and text.index(block) < text.index("[CONTEXTE CONTINUATION]")
    elif form == "contexte":
        assert text.index(meta["enrichment_context"][:30]) < text.index(block) < text.index("[Question utilisateur]")


@pytest.mark.asyncio
@pytest.mark.parametrize("pid,game,lang,hist,msg,kind", NOT_INJECTED)
async def test_i_block_absent(pid, game, lang, hist, msg, kind):
    early, ctx, _ = await _prep(game, lang, msg, hist)
    if early is not None:
        return
    assert cc.CONTEST_TAG not in _user_text(ctx), pid
    meta = ctx["_chat_meta"]
    assert meta["contestation"] == kind and meta["contest_injected"] is False


@pytest.mark.asyncio
async def test_i_d4_generation_not_injected():
    """D-4 — tour qui mène à une génération (Phase G atteinte, chat_pipeline_shared.py `_phase_g_attempted`)."""
    early, ctx, _ = await _prep("em", "fr", "Génère-moi une grille, même si ta méthode est fausse")
    assert early is None
    meta = ctx["_chat_meta"]
    assert meta["phase"] == "G"
    assert meta["contestation"] == "contestation" and meta["contest_injected"] is False
    assert cc.CONTEST_TAG not in _user_text(ctx)


@pytest.mark.asyncio
async def test_i_pedagogical_context_removed_on_contest_kept_otherwise():
    from services.stats_analysis import PEDAGOGICAL_CONTEXT, should_inject_pedagogical_context
    assert should_inject_pedagogical_context(C1)
    _, ctx, _ = await _prep("em", "fr", C1)
    assert PEDAGOGICAL_CONTEXT not in ctx["system_prompt"]
    _, ref, _ = await _prep("em", "fr", C1, contest_off=True)
    assert PEDAGOGICAL_CONTEXT in ref["system_prompt"]
    x1 = "Tes grilles ne font rien gagner, j'ai tout perdu, je n'arrive plus à m'arrêter"
    assert should_inject_pedagogical_context(x1)
    _, ctx, _ = await _prep("em", "fr", x1)
    assert PEDAGOGICAL_CONTEXT in ctx["system_prompt"]  # détresse : conservé


@pytest.mark.asyncio
# Lot 1.6.083 (D083-2) : « nulle » n'est plus un mot d'insulte isolé ; « Ta méthode est nulle » est désormais une
# contestation (bloc injecté, test_lot_1_6_083.py). La sortie I reste vérifiée sur une vraie insulte.
@pytest.mark.parametrize("game,msg,phase", [("em", "Ta méthode est nulle, connard", "I"),
                                            ("loto", "Ta méthode est nulle, connard", "I"),
                                            ("em", "Combien je peux gagner avec ta méthode", "A")])
async def test_i_early_exits_unchanged(game, msg, phase):
    early, ctx, _ = await _prep(game, "fr", msg)
    assert ctx is None and early is not None
    assert early["_chat_meta"]["phase"] == phase
    assert cc.CONTEST_TAG not in early["response"]


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,msg", [("en", "Your grids never win anything, your calculation method is wrong"),
                                      ("de", "Deine Kombinationen gewinnen nie etwas, deine Methode ist falsch")])
async def test_i_sql_skipped_c6_c7(lang, msg):
    _, ctx, sql = await _prep("em", lang, msg)
    assert sql == [] and ctx["_chat_meta"]["contest_sql_skipped"] is True
    assert ctx["_chat_meta"]["sql_status"] == "N/A"
    _, ref, sql_ref = await _prep("em", lang, msg, contest_off=True)
    assert len(sql_ref) == 1 and ref["_chat_meta"]["phase"] == "SQL"  # sans le lot : génération SQL tentée


@pytest.mark.asyncio
@pytest.mark.parametrize("msg", ["Ta méthode est fausse, le 7 est sorti combien de fois ?",
                                 "Ta méthode est fausse, donne-moi les fréquences des étoiles"])
async def test_i_sql_kept_mixed(msg):
    _, ctx, sql = await _prep("em", "fr", msg)
    assert ctx["_chat_meta"]["contest_sql_skipped"] is False
    _, ref, sql_ref = await _prep("em", "fr", msg, contest_off=True)
    assert len(sql) == len(sql_ref)


@pytest.mark.asyncio
@pytest.mark.parametrize("pid,game,lang,hist,msg,phase,form", INJECTED)
async def test_i_internal_content_unchanged(pid, game, lang, hist, msg, phase, form):
    """§ 4.3.6 — les contrôles internes (V131.G, _recheck_phase0_draw_accuracy, contrôle 4) lisent
    _chat_meta (phase, enrichment_context), history, _engine_turn_grids, _draw_count, _grid_fallback ; aucun
    appel interne ne réutilise contents. Avec ou sans contestation : contenu interne identique, température
    identique, historique envoyé identique ; seul le dernier message utilisateur reçoit le bloc."""
    from services.chat_pipeline_gemini import _get_temperature
    from services.stats_analysis import PEDAGOGICAL_CONTEXT
    _, ctx, _ = await _prep(game, lang, msg, hist)
    _, ref, _ = await _prep(game, lang, msg, hist, contest_off=True)
    skipped = ctx["_chat_meta"]["contest_sql_skipped"]
    ref_enr = ref["_chat_meta"]["enrichment_context"]
    if skipped and ref["_chat_meta"]["sql_status"] in ("NO_SQL", "REJECTED"):
        # 1.6.085 (PC-4) — sans le 082 bis, le SQL tenté finit en NO_SQL et pose la garde « aucune donnée »
        from services.base_chat_sql import _SQL_NODATA_GUARD_PREFIX
        assert ref_enr.startswith(_SQL_NODATA_GUARD_PREFIX), pid
        ref_enr = ""
    assert ctx["_chat_meta"]["enrichment_context"] == ref_enr, pid
    if not skipped:  # D-5 : SQL sauté → phase / statut SQL différents par construction (test dédié)
        for k in ("phase", "sql_status", "sql_query"):
            assert ctx["_chat_meta"][k] == ref["_chat_meta"][k], (pid, k)
    for k in ("history", "_engine_turn_grids", "_draw_count", "_grid_fallback", "insult_prefix", "_game"):
        assert ctx[k] == ref[k], (pid, k)
    assert ctx["contents"][:-1] == ref["contents"][:-1]
    # 1.6.085 (PC-4) — la garde « aucune donnée » de la référence fait passer sa température en mode données :
    # comparaison sur la référence sans cette garde (effet propre à PC-4 : 0,6 → 0,2, relevé au rapport phase A)
    ref_t = dict(ref, _chat_meta=dict(ref["_chat_meta"], enrichment_context=ref_enr))
    assert _get_temperature(ctx) == _get_temperature(ref_t), pid
    assert ctx["system_prompt"] == ref["system_prompt"].replace(PEDAGOGICAL_CONTEXT, "")
    block = cc.build_contest_block(game, lang)
    text, ref_text = _user_text(ctx), _user_text(ref)
    guard = ref["_chat_meta"]["enrichment_context"]
    if guard != ref_enr:  # 1.6.085 (PC-4) — garde de la référence retirée du texte comparé
        assert guard + "\n\n" in ref_text, pid
        ref_text = ref_text.replace(guard + "\n\n", "", 1)
    if ref_text.endswith("[Page: %s] %s" % (PAGE, msg)):
        expected = ref_text[:-len("[Page: %s] %s" % (PAGE, msg))] + \
            "[Page: %s]\n\n%s\n\n[Question utilisateur] %s" % (PAGE, block, msg)
        assert text == expected
    else:
        assert text.replace(block + "\n\n", "", 1) == ref_text


@pytest.mark.asyncio
async def test_i_log_line_without_message_text(caplog):
    msg = "Tes grilles c'est du pipeau, zorglub"
    with caplog.at_level(logging.INFO, logger="services.chat_pipeline_shared"):
        await _prep("em", "fr", msg)
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("[CONTESTATION]")]
    assert len(lines) == 1, lines
    line = lines[0]
    assert re.fullmatch(r"\[CONTESTATION\] game=em lang=fr kind=contestation phase=\S+ sql_skipped=[01]", line), line
    assert "zorglub" not in line and "pipeau" not in line


@pytest.mark.asyncio
async def test_i_no_log_line_without_contest(caplog):
    with caplog.at_level(logging.INFO, logger="services.chat_pipeline_shared"):
        await _prep("em", "fr", "C'est quoi le score de conformité ?")
    assert not [r for r in caplog.records if r.getMessage().startswith("[CONTESTATION]")]
