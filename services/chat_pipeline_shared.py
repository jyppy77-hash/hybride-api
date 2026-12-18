"""
Shared helpers for Loto and EM chat pipelines — V71 R3a.

Extracts mechanically identical blocks from chat_pipeline.py and chat_pipeline_em.py.
Callables are passed as parameters so that test patches on module-level bindings
in the pipeline files continue to work.

Extracted blocks:
- sse_event: SSE event formatter (was duplicated as _sse_event / _sse_event_em)
- log_from_meta: chat_logger wrapper (was _log_from_meta / _log_from_meta_em)
- build_gemini_contents: history processing loop (insult-stripping, role mapping)
- run_text_to_sql: Phase SQL block (~80 lines)
- call_gemini_and_respond: handle_chat Gemini call + response extraction + fallback
- stream_and_respond: handle_chat_stream SSE streaming loop + fallback
- handle_pitch_common: pitch validation + Gemini call + JSON parsing
- parse_pitch_json: backtick cleaning + JSON parse + sanitize

Shared constants (V72):
- _QUESTION_KEYWORDS_INSULT: Phase I keyword detection (6 langs)
- _QUESTION_KEYWORDS_COMPLIMENT: Phase C keyword detection (6 langs)
- ANTI_REINTRO_BLOCK: anti-re-introduction system prompt block
- _TIRAGE_NOT_FOUND_LOTO / _TIRAGE_NOT_FOUND_EM: tirage introuvable i18n messages
"""

import os
import re
import asyncio
import logging
import time
import importlib
from collections.abc import AsyncGenerator

from datetime import date as _date_cls

from services.base_chat_sql import _SQL_LIMIT_MESSAGES, _MAX_SQL_INPUT_LENGTH, _JOURS_FR
from services.base_chat_sql import _SQL_UNAVAILABLE_GUARD, _SQL_UNAVAILABLE_MESSAGES
from services.base_chat_sql import _SQL_NODATA_GUARD_PREFIX, _SQL_NODATA_GUARDS  # 1.6.085 (PC-4)
from db_cloudsql import ReadonlyPoolUnavailable
from services.base_chat_detect_temporal import _is_relative_weekday  # V141 A.4 Patch V131.G-bis
from services.base_chat_detect_temporal import _has_tirage_keyword  # Lot Gemini 1 G12a
from services.base_chat_detect_temporal import _mask_dates  # Lot 1.6.073 — garde « question sur un numéro »
from services.chat_utils import _format_date_fr
from services.base_chat_utils import _format_last_draw_context
from services.base_chat_utils import _P_TIES_FETCH  # Lot 1.6.074 D3
from services.stats_analysis import should_inject_pedagogical_context, PEDAGOGICAL_CONTEXT
from services.chat_contestation import (  # Lot 1.6.082 bis (variante B)
    build_contest_block, contest_lang, detect_contestation, wants_data,
)
from services.chat_contestation import (  # Lot 1.6.083 — détresse 6 langues, aide
    detect_detresse_any, help_present,
)
from services.base_chat_detect_guardrails import is_priority_contest  # Lot 1.6.083 (D083-4, A bis-3)
from services.decay_state import get_decay_state
from config.engine import STRICT_HALLUCINATION_BLOCK_ENABLED  # V131.G
from config.engine import STRICT_STAT_CHECK_ENABLED  # Lot 1.6.065 — contrôle 4
from services.base_chat_detect_generation import (  # Lot 1.6.065 D1
    _detect_generation_followup, _is_generation_followup_text, _followup_grid_count,
)
from services.base_chat_detect_intent import _detect_opinion_followup  # Lot 1.6.065 D2
from services.chat_stat_check import ENGINE_SCORES  # Lot 1.6.065 — scores possibles du moteur

# F15 V83: Gemini interaction helpers extracted to chat_pipeline_gemini.py
from services.chat_pipeline_gemini import (  # noqa: F401 — re-exported for backward compat
    sse_event, log_from_meta, build_gemini_contents,
    call_gemini_and_respond, stream_and_respond,
    parse_pitch_json, handle_pitch_common,
    _MAX_HISTORY_MESSAGES_CONTINUATION,  # V131.F — truncation Phase 0/AFFIRMATION
)

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════
# Shared constants — V72 F01/F03/F04/F07
# ═══════════════════════════════════════════════════════

# F01 V74: language names for system prompt injection when lang != "fr"
_LANG_NAMES = {
    "en": "anglais",
    "es": "espagnol",
    "pt": "portugais",
    "de": "allemand",
    "nl": "néerlandais",
}

# F03: _has_question keywords — shared across Phase I (Loto+EM)
# Used to detect if an insult/compliment message also contains a real question.
_QUESTION_KEYWORDS_INSULT = (
    # FR
    "numéro", "numero", "tirage", "grille", "fréquence", "frequence",
    "classement", "statistique", "stat", "analyse", "prochain",
    "étoile", "etoile",
    # EN
    "number", "draw", "grid", "frequency", "ranking", "statistic",
    "analysis", "next", "star",
    # ES (F01: was missing in EM)
    "número", "sorteo", "resultado", "cuadrícula", "combinación", "estrella",
    # PT
    "sorteio", "grelha",
    # DE
    "ziehung", "zahlen", "ergebnis", "kombination", "stern",
    # NL
    "trekking", "nummers", "resultaat", "combinatie", "ster",
)

# F03: _has_question_c keywords — shared across Phase C (Loto+EM)
_QUESTION_KEYWORDS_COMPLIMENT = (
    # FR
    "numéro", "numero", "tirage", "grille", "fréquence", "frequence",
    "combien", "c'est quoi", "quel", "quelle", "comment", "pourquoi",
    "classement", "statistique", "stat", "analyse",
    "étoile", "etoile",
    # EN
    "number", "draw", "grid", "frequency", "ranking", "how",
    "what", "which", "why", "star",
    # ES
    "número", "sorteo", "estrella", "cuánto", "cuál",
    # PT
    "sorteio", "estrela", "quanto", "qual",
    # DE
    "ziehung", "zahlen", "stern", "wie", "welche",
    # NL
    "trekking", "nummers", "ster", "hoeveel", "welke",
)

# F04: Anti-re-introduction block — injected into system prompt (both pipelines)
ANTI_REINTRO_BLOCK = (
    "\n\n[RAPPEL CRITIQUE — ANTI-RE-PRÉSENTATION]\n"
    "Le message de bienvenue affiché côté interface a DÉJÀ présenté HYBRIDE à l'utilisateur. "
    "Tu t'es DÉJÀ présenté. NE TE RE-PRÉSENTE PAS. "
    "Ne dis PAS 'Je suis HYBRIDE', 'I'm HYBRIDE', 'Soy HYBRIDE', 'Eu sou HYBRIDE', "
    "'Ich bin HYBRIDE', 'Ik ben HYBRIDE', etc. "
    "Ne dis PAS 'Salut !', 'Hello !', 'Hi !', 'Hola !', 'Olá !', 'Hallo !' en début de réponse "
    "s'il ne t'a pas salué. "
    "Va DIRECTEMENT à la réponse à sa question."
)

# F07: Tirage not found messages — i18n 6 langs
_TIRAGE_NOT_FOUND_LOTO = {
    "fr": (
        "[RÉSULTAT TIRAGE — INTROUVABLE]\n"
        "Aucun tirage trouvé en base de données pour la date du {date}.\n"
        "IMPORTANT : Ne PAS inventer de numéros. Indique simplement que "
        "ce tirage n'est pas disponible dans la base.\n"
        "Les tirages du Loto ont lieu les lundi, mercredi et samedi."
    ),
    "en": (
        "[DRAW RESULT — NOT FOUND]\n"
        "No draw found in the database for the date {date}.\n"
        "IMPORTANT: Do NOT invent numbers. Simply state that "
        "this draw is not available in the database.\n"
        "Loto draws take place on Monday, Wednesday and Saturday."
    ),
    "es": (
        "[RESULTADO SORTEO — NO ENCONTRADO]\n"
        "No se ha encontrado ningún sorteo en la base de datos para la fecha {date}.\n"
        "IMPORTANTE: NO inventes números. Indica simplemente que "
        "este sorteo no está disponible en la base de datos.\n"
        "Los sorteos del Loto tienen lugar los lunes, miércoles y sábados."
    ),
    "pt": (
        "[RESULTADO SORTEIO — NÃO ENCONTRADO]\n"
        "Nenhum sorteio encontrado na base de dados para a data {date}.\n"
        "IMPORTANTE: NÃO inventes números. Indica simplesmente que "
        "este sorteio não está disponível na base de dados.\n"
        "Os sorteios do Loto realizam-se às segundas, quartas e sábados."
    ),
    "de": (
        "[ZIEHUNGSERGEBNIS — NICHT GEFUNDEN]\n"
        "Keine Ziehung in der Datenbank für das Datum {date} gefunden.\n"
        "WICHTIG: Erfinde KEINE Zahlen. Gib einfach an, dass "
        "diese Ziehung nicht in der Datenbank verfügbar ist.\n"
        "Die Loto-Ziehungen finden montags, mittwochs und samstags statt."
    ),
    "nl": (
        "[TREKKINGSRESULTAAT — NIET GEVONDEN]\n"
        "Geen trekking gevonden in de database voor de datum {date}.\n"
        "BELANGRIJK: Verzin GEEN nummers. Geef gewoon aan dat "
        "deze trekking niet beschikbaar is in de database.\n"
        "De Loto-trekkingen vinden plaats op maandag, woensdag en zaterdag."
    ),
}

_TIRAGE_NOT_FOUND_EM = {
    "fr": (
        "[RÉSULTAT TIRAGE — INTROUVABLE]\n"
        "Aucun tirage trouvé en base de données pour la date du {date}.\n"
        "IMPORTANT : Ne PAS inventer de numéros. Indique simplement que "
        "ce tirage n'est pas disponible dans la base.\n"
        "Les tirages EuroMillions ont lieu les mardi et vendredi."
    ),
    "en": (
        "[DRAW RESULT — NOT FOUND]\n"
        "No draw found in the database for the date {date}.\n"
        "IMPORTANT: Do NOT invent numbers. Simply state that "
        "this draw is not available in the database.\n"
        "EuroMillions draws take place on Tuesday and Friday."
    ),
    "es": (
        "[RESULTADO SORTEO — NO ENCONTRADO]\n"
        "No se ha encontrado ningún sorteo en la base de datos para la fecha {date}.\n"
        "IMPORTANTE: NO inventes números. Indica simplemente que "
        "este sorteo no está disponible en la base de datos.\n"
        "Los sorteos de EuroMillions tienen lugar los martes y viernes."
    ),
    "pt": (
        "[RESULTADO SORTEIO — NÃO ENCONTRADO]\n"
        "Nenhum sorteio encontrado na base de dados para a data {date}.\n"
        "IMPORTANTE: NÃO inventes números. Indica simplesmente que "
        "este sorteio não está disponível na base de dados.\n"
        "Os sorteios do EuroMillions realizam-se às terças e sextas."
    ),
    "de": (
        "[ZIEHUNGSERGEBNIS — NICHT GEFUNDEN]\n"
        "Keine Ziehung in der Datenbank für das Datum {date} gefunden.\n"
        "WICHTIG: Erfinde KEINE Zahlen. Gib einfach an, dass "
        "diese Ziehung nicht in der Datenbank verfügbar ist.\n"
        "Die EuroMillions-Ziehungen finden dienstags und freitags statt."
    ),
    "nl": (
        "[TREKKINGSRESULTAAT — NIET GEVONDEN]\n"
        "Geen trekking gevonden in de database voor de datum {date}.\n"
        "BELANGRIJK: Verzin GEEN nummers. Geef gewoon aan dat "
        "deze trekking niet beschikbaar is in de database.\n"
        "De EuroMillions-trekkingen vinden plaats op dinsdag en vrijdag."
    ),
}

# V141 A.3 — CTA Phase T : tirage future tombant SUR un jour de tirage du jeu.
# Encourage la génération de grille HYBRIDE plutôt que "tirage introuvable".
_DRAW_PENDING_CTA_LOTO = {
    "fr": (
        "[CONTEXTE TIRAGE À VENIR]\n"
        "Le tirage du Loto du {date} n'a pas encore eu lieu. "
        "Tu peux proposer à l'utilisateur de générer une grille HYBRIDE "
        "en lui rappelant que le moteur HYBRIDE optimise les statistiques "
        "des tirages passés (jamais une garantie de gain)."
    ),
    "en": (
        "[UPCOMING DRAW CONTEXT]\n"
        "The Loto draw on {date} has not taken place yet. "
        "You may suggest the user to generate a HYBRIDE grid, "
        "reminding them that the HYBRIDE engine optimises statistics "
        "from past draws (never a guarantee of winning)."
    ),
    "es": (
        "[CONTEXTO SORTEO PRÓXIMO]\n"
        "El sorteo del Loto del {date} aún no se ha celebrado. "
        "Puedes proponer al usuario generar una cuadrícula HYBRIDE, "
        "recordándole que el motor HYBRIDE optimiza las estadísticas "
        "de sorteos pasados (nunca una garantía de ganar)."
    ),
    "pt": (
        "[CONTEXTO SORTEIO PRÓXIMO]\n"
        "O sorteio do Loto do {date} ainda não se realizou. "
        "Podes propor ao utilizador gerar uma grelha HYBRIDE, "
        "lembrando-lhe que o motor HYBRIDE otimiza as estatísticas "
        "dos sorteios passados (nunca uma garantia de ganho)."
    ),
    "de": (
        "[KONTEXT BEVORSTEHENDE ZIEHUNG]\n"
        "Die Loto-Ziehung vom {date} hat noch nicht stattgefunden. "
        "Du kannst dem Benutzer vorschlagen, einen HYBRIDE-Tipp zu erstellen, "
        "und ihn daran erinnern, dass die HYBRIDE-Engine Statistiken "
        "vergangener Ziehungen optimiert (niemals eine Gewinngarantie)."
    ),
    "nl": (
        "[CONTEXT AANSTAANDE TREKKING]\n"
        "De Loto-trekking van {date} heeft nog niet plaatsgevonden. "
        "Je kunt de gebruiker voorstellen een HYBRIDE-rooster te genereren "
        "en hem eraan herinneren dat de HYBRIDE-engine statistieken "
        "van vorige trekkingen optimaliseert (nooit een winstgarantie)."
    ),
}

_DRAW_PENDING_CTA_EM = {
    "fr": (
        "[CONTEXTE TIRAGE À VENIR]\n"
        "Le tirage EuroMillions du {date} n'a pas encore eu lieu. "
        "Tu peux proposer à l'utilisateur de générer une grille HYBRIDE "
        "(5 numéros + 2 étoiles), en lui rappelant que le moteur HYBRIDE "
        "optimise les statistiques des tirages passés (jamais une garantie de gain)."
    ),
    "en": (
        "[UPCOMING DRAW CONTEXT]\n"
        "The EuroMillions draw on {date} has not taken place yet. "
        "You may suggest the user to generate a HYBRIDE grid "
        "(5 numbers + 2 stars), reminding them that the HYBRIDE engine "
        "optimises statistics from past draws (never a guarantee of winning)."
    ),
    "es": (
        "[CONTEXTO SORTEO PRÓXIMO]\n"
        "El sorteo de EuroMillions del {date} aún no se ha celebrado. "
        "Puedes proponer al usuario generar una cuadrícula HYBRIDE "
        "(5 números + 2 estrellas), recordándole que el motor HYBRIDE "
        "optimiza las estadísticas de sorteos pasados (nunca una garantía de ganar)."
    ),
    "pt": (
        "[CONTEXTO SORTEIO PRÓXIMO]\n"
        "O sorteio do EuroMillions do {date} ainda não se realizou. "
        "Podes propor ao utilizador gerar uma grelha HYBRIDE "
        "(5 números + 2 estrelas), lembrando-lhe que o motor HYBRIDE "
        "otimiza as estatísticas dos sorteios passados (nunca uma garantia de ganho)."
    ),
    "de": (
        "[KONTEXT BEVORSTEHENDE ZIEHUNG]\n"
        "Die EuroMillions-Ziehung vom {date} hat noch nicht stattgefunden. "
        "Du kannst dem Benutzer vorschlagen, einen HYBRIDE-Tipp zu erstellen "
        "(5 Zahlen + 2 Sterne), und ihn daran erinnern, dass die HYBRIDE-Engine "
        "Statistiken vergangener Ziehungen optimiert (niemals eine Gewinngarantie)."
    ),
    "nl": (
        "[CONTEXT AANSTAANDE TREKKING]\n"
        "De EuroMillions-trekking van {date} heeft nog niet plaatsgevonden. "
        "Je kunt de gebruiker voorstellen een HYBRIDE-rooster te genereren "
        "(5 nummers + 2 sterren), en hem eraan herinneren dat de HYBRIDE-engine "
        "statistieken van vorige trekkingen optimaliseert (nooit een winstgarantie)."
    ),
}

# V141 A.3 — CTA Phase T : tirage future tombant SUR un jour SANS tirage de ce jeu.
# Ex : utilisateur demande "jeudi 14 mai 2026" pour Loto (Loto = lun/mer/sam).
_NO_DRAW_THIS_DAY_LOTO = {
    "fr": (
        "[CONTEXTE PAS DE TIRAGE CE JOUR]\n"
        "Le {date} n'est pas un jour de tirage du Loto (lundi, mercredi, samedi). "
        "Aucun tirage ne sera effectué à cette date. "
        "Tu peux proposer à l'utilisateur de générer une grille HYBRIDE pour le "
        "prochain tirage en date, en lui rappelant que le moteur HYBRIDE optimise "
        "les statistiques des tirages passés (jamais une garantie de gain)."
    ),
    "en": (
        "[NO DRAW THIS DAY CONTEXT]\n"
        "{date} is not a Loto draw day (Monday, Wednesday, Saturday). "
        "No draw will be held on this date. "
        "You may suggest the user to generate a HYBRIDE grid for the next "
        "scheduled draw, reminding them that the HYBRIDE engine optimises "
        "statistics from past draws (never a guarantee of winning)."
    ),
    "es": (
        "[CONTEXTO SIN SORTEO ESE DÍA]\n"
        "El {date} no es un día de sorteo del Loto (lunes, miércoles, sábado). "
        "No se celebrará ningún sorteo en esa fecha. "
        "Puedes proponer al usuario generar una cuadrícula HYBRIDE para el "
        "próximo sorteo previsto, recordándole que el motor HYBRIDE optimiza "
        "las estadísticas de sorteos pasados (nunca una garantía de ganar)."
    ),
    "pt": (
        "[CONTEXTO SEM SORTEIO NESTE DIA]\n"
        "O {date} não é um dia de sorteio do Loto (segunda, quarta, sábado). "
        "Não será realizado nenhum sorteio nessa data. "
        "Podes propor ao utilizador gerar uma grelha HYBRIDE para o próximo "
        "sorteio agendado, lembrando-lhe que o motor HYBRIDE otimiza as "
        "estatísticas dos sorteios passados (nunca uma garantia de ganho)."
    ),
    "de": (
        "[KONTEXT KEINE ZIEHUNG AN DIESEM TAG]\n"
        "Der {date} ist kein Loto-Ziehungstag (Montag, Mittwoch, Samstag). "
        "An diesem Datum findet keine Ziehung statt. "
        "Du kannst dem Benutzer vorschlagen, einen HYBRIDE-Tipp für die nächste "
        "anstehende Ziehung zu erstellen, und ihn daran erinnern, dass die "
        "HYBRIDE-Engine Statistiken vergangener Ziehungen optimiert "
        "(niemals eine Gewinngarantie)."
    ),
    "nl": (
        "[CONTEXT GEEN TREKKING OP DEZE DAG]\n"
        "{date} is geen Loto-trekkingsdag (maandag, woensdag, zaterdag). "
        "Op deze datum zal geen trekking plaatsvinden. "
        "Je kunt de gebruiker voorstellen een HYBRIDE-rooster te genereren "
        "voor de volgende geplande trekking, en hem eraan herinneren dat de "
        "HYBRIDE-engine statistieken van vorige trekkingen optimaliseert "
        "(nooit een winstgarantie)."
    ),
}

_NO_DRAW_THIS_DAY_EM = {
    "fr": (
        "[CONTEXTE PAS DE TIRAGE CE JOUR]\n"
        "Le {date} n'est pas un jour de tirage EuroMillions (mardi, vendredi). "
        "Aucun tirage ne sera effectué à cette date. "
        "Tu peux proposer à l'utilisateur de générer une grille HYBRIDE pour le "
        "prochain tirage en date, en lui rappelant que le moteur HYBRIDE optimise "
        "les statistiques des tirages passés (jamais une garantie de gain)."
    ),
    "en": (
        "[NO DRAW THIS DAY CONTEXT]\n"
        "{date} is not a EuroMillions draw day (Tuesday, Friday). "
        "No draw will be held on this date. "
        "You may suggest the user to generate a HYBRIDE grid for the next "
        "scheduled draw, reminding them that the HYBRIDE engine optimises "
        "statistics from past draws (never a guarantee of winning)."
    ),
    "es": (
        "[CONTEXTO SIN SORTEO ESE DÍA]\n"
        "El {date} no es un día de sorteo de EuroMillions (martes, viernes). "
        "No se celebrará ningún sorteo en esa fecha. "
        "Puedes proponer al usuario generar una cuadrícula HYBRIDE para el "
        "próximo sorteo previsto, recordándole que el motor HYBRIDE optimiza "
        "las estadísticas de sorteos pasados (nunca una garantía de ganar)."
    ),
    "pt": (
        "[CONTEXTO SEM SORTEIO NESTE DIA]\n"
        "O {date} não é um dia de sorteio do EuroMillions (terça, sexta). "
        "Não será realizado nenhum sorteio nessa data. "
        "Podes propor ao utilizador gerar uma grelha HYBRIDE para o próximo "
        "sorteio agendado, lembrando-lhe que o motor HYBRIDE otimiza as "
        "estatísticas dos sorteios passados (nunca uma garantia de ganho)."
    ),
    "de": (
        "[KONTEXT KEINE ZIEHUNG AN DIESEM TAG]\n"
        "Der {date} ist kein EuroMillions-Ziehungstag (Dienstag, Freitag). "
        "An diesem Datum findet keine Ziehung statt. "
        "Du kannst dem Benutzer vorschlagen, einen HYBRIDE-Tipp für die nächste "
        "anstehende Ziehung zu erstellen, und ihn daran erinnern, dass die "
        "HYBRIDE-Engine Statistiken vergangener Ziehungen optimiert "
        "(niemals eine Gewinngarantie)."
    ),
    "nl": (
        "[CONTEXT GEEN TREKKING OP DEZE DAG]\n"
        "{date} is geen EuroMillions-trekkingsdag (dinsdag, vrijdag). "
        "Op deze datum zal geen trekking plaatsvinden. "
        "Je kunt de gebruiker voorstellen een HYBRIDE-rooster te genereren "
        "voor de volgende geplande trekking, en hem eraan herinneren dat de "
        "HYBRIDE-engine statistieken van vorige trekkingen optimaliseert "
        "(nooit een winstgarantie)."
    ),
}

# V96: Guard — Phase T found data for ONE date, warn Gemini not to invent others
_TIRAGE_SINGLE_DATE_GUARD = {
    "fr": (
        "\n[AVERTISSEMENT — DONNÉE UNIQUE]\n"
        "Les données ci-dessus concernent UNIQUEMENT le tirage du {date}. "
        "Tu N'AS PAS de données pour d'autres tirages mentionnés dans la question. "
        "Pour tout autre tirage non fourni ci-dessus, réponds que tu n'as pas cette donnée "
        "et propose de chercher une date à la fois. Ne JAMAIS inventer de numéros."
    ),
    "en": (
        "\n[WARNING — SINGLE DATA POINT]\n"
        "The data above covers ONLY the draw on {date}. "
        "You do NOT have data for any other draws mentioned in the question. "
        "For any other draw not provided above, respond that you don't have that data "
        "and offer to look up one date at a time. NEVER invent numbers."
    ),
    "es": (
        "\n[ADVERTENCIA — DATO ÚNICO]\n"
        "Los datos anteriores cubren ÚNICAMENTE el sorteo del {date}. "
        "NO tienes datos de otros sorteos mencionados en la pregunta. "
        "Para cualquier otro sorteo no proporcionado, responde que no tienes ese dato. "
        "NUNCA inventes números."
    ),
    "pt": (
        "\n[AVISO — DADO ÚNICO]\n"
        "Os dados acima cobrem APENAS o sorteio de {date}. "
        "NÃO tens dados de outros sorteios mencionados na pergunta. "
        "Para qualquer outro sorteio não fornecido, responde que não tens esse dado. "
        "NUNCA inventes números."
    ),
    "de": (
        "\n[WARNUNG — EINZELNE DATEN]\n"
        "Die obigen Daten betreffen NUR die Ziehung vom {date}. "
        "Du hast KEINE Daten für andere in der Frage erwähnte Ziehungen. "
        "Für jede andere nicht bereitgestellte Ziehung antworte, dass du diese Daten nicht hast. "
        "NIEMALS Zahlen erfinden."
    ),
    "nl": (
        "\n[WAARSCHUWING — ENKEL GEGEVEN]\n"
        "De bovenstaande gegevens betreffen ALLEEN de trekking van {date}. "
        "Je hebt GEEN gegevens voor andere trekkingen in de vraag. "
        "Voor elke andere niet verstrekte trekking, antwoord dat je die gegevens niet hebt. "
        "NOOIT nummers verzinnen."
    ),
}

# V96: Guard — Phase T detected but exception occurred, no data available
_TIRAGE_ERROR_GUARD = {
    "fr": (
        "[RÉSULTAT TIRAGE — ERREUR]\n"
        "Une erreur s'est produite lors de la recherche du tirage demandé.\n"
        "IMPORTANT : Ne PAS inventer de numéros. Indique simplement qu'une "
        "erreur technique empêche de retrouver ce tirage pour le moment."
    ),
    "en": (
        "[DRAW RESULT — ERROR]\n"
        "An error occurred while looking up the requested draw.\n"
        "IMPORTANT: Do NOT invent numbers. Simply state that a "
        "technical error prevents retrieving this draw at the moment."
    ),
    "es": (
        "[RESULTADO SORTEO — ERROR]\n"
        "Se produjo un error al buscar el sorteo solicitado.\n"
        "IMPORTANTE: NO inventes números. Indica simplemente que un "
        "error técnico impide recuperar este sorteo en este momento."
    ),
    "pt": (
        "[RESULTADO SORTEIO — ERRO]\n"
        "Ocorreu um erro ao procurar o sorteio solicitado.\n"
        "IMPORTANTE: NÃO inventes números. Indica simplesmente que um "
        "erro técnico impede a recuperação deste sorteio neste momento."
    ),
    "de": (
        "[ZIEHUNGSERGEBNIS — FEHLER]\n"
        "Bei der Suche nach der angeforderten Ziehung ist ein Fehler aufgetreten.\n"
        "WICHTIG: Erfinde KEINE Zahlen. Gib einfach an, dass ein "
        "technischer Fehler das Abrufen dieser Ziehung derzeit verhindert."
    ),
    "nl": (
        "[TREKKINGSRESULTAAT — FOUT]\n"
        "Er is een fout opgetreden bij het opzoeken van de gevraagde trekking.\n"
        "BELANGRIJK: Verzin GEEN nummers. Geef gewoon aan dat een "
        "technische fout het ophalen van deze trekking momenteel verhindert."
    ),
}

# Lot phase P — combinaison précise non calculable (paire en erreur, SQL en
# échec : 429, disjoncteur, timeout, rejet). Consigne interne en FR (code-matched),
# message transmis dans la langue de l'utilisateur. Jamais de top 5 en repli (Q9).
_COMBO_UNAVAILABLE_PAIR_GUARD = (
    "[CORRÉLATIONS DE PAIRES — INDISPONIBLE]\nCalcul momentanément impossible : ne cite AUCUN "
    "chiffre, date ni numéro de tirage. Transmets ce message : "
)
_COMBO_UNAVAILABLE_SQL_GUARD = (
    "[RÉSULTAT SQL — INDISPONIBLE]\nCalcul momentanément impossible : ne cite AUCUN "
    "chiffre, date ni numéro de tirage. Transmets ce message : "
)
_COMBO_UNAVAILABLE_MESSAGES = {
    "fr": "Je ne peux pas calculer cette combinaison pour le moment. Réessaie dans quelques minutes : "
          "je préfère ne donner aucun chiffre plutôt qu'un chiffre inexact.",
    "en": "I can't calculate this combination right now. Please try again in a few minutes: "
          "I'd rather give no figure than an inaccurate one.",
    "es": "No puedo calcular esta combinación en este momento. Vuelve a intentarlo en unos minutos: "
          "prefiero no dar ninguna cifra antes que una cifra inexacta.",
    "pt": "Não consigo calcular esta combinação neste momento. Tenta novamente daqui a alguns minutos: "
          "prefiro não dar nenhum número a dar um número inexato.",
    "de": "Ich kann diese Kombination gerade nicht berechnen. Versuche es in ein paar Minuten erneut: "
          "Ich nenne lieber keine Zahl als eine ungenaue.",
    "nl": "Ik kan deze combinatie nu niet berekenen. Probeer het over een paar minuten opnieuw: "
          "ik geef liever geen cijfer dan een onjuist cijfer.",
}

# Lot Gemini 1 G5 — repli grille : si Gemini échoue (429, zéro chunk, disjoncteur,
# exception, blocage strict), l'utilisateur reçoit quand même la grille du moteur,
# écrite par HYBRIDE (jamais réécrite par Gemini).
_GRID_FALLBACK_I18N = {
    "fr": ("🎲 Grille HYBRIDE", " : ", "Chance", "Étoiles", "(commentaire IA momentanément indisponible)"),
    "en": ("🎲 HYBRIDE grid", ": ", "Lucky number", "Stars", "(AI commentary temporarily unavailable)"),
    "es": ("🎲 Combinación HYBRIDE", ": ", "Número de la suerte", "Estrellas",
           "(comentario de la IA momentáneamente no disponible)"),
    "pt": ("🎲 Grelha HYBRIDE", ": ", "Número da sorte", "Estrelas",
           "(comentário da IA momentaneamente indisponível)"),
    "de": ("🎲 HYBRIDE-Kombination", ": ", "Glückszahl", "Sterne", "(KI-Kommentar vorübergehend nicht verfügbar)"),
    "nl": ("🎲 HYBRIDE-combinatie", ": ", "Geluksnummer", "Sterren", "(AI-commentaar tijdelijk niet beschikbaar)"),
}


def _format_grid_fallback(grids: list, game: str, lang: str) -> str:
    """Grille(s) du moteur en texte déterministe 6 langues (Loto : chance ; EM : 2 étoiles)."""
    label, sep, chance_lbl, stars_lbl, note = _GRID_FALLBACK_I18N.get(lang, _GRID_FALLBACK_I18N["fr"])
    lines = []
    for idx, grid in enumerate(grids, 1):
        line = " - ".join(str(n) for n in grid.get("nums", []))
        if game == "em" and grid.get("etoiles"):
            line += f" · {stars_lbl} " + " - ".join(str(s) for s in grid["etoiles"])
        elif game != "em" and grid.get("chance") is not None:
            line += f" · {chance_lbl} {grid['chance']}"
        head = label if len(grids) == 1 else f"{label} {idx}"
        lines.append(f"{head}{sep}{line}")
    if len(lines) == 1:
        return f"{lines[0]} {note}"
    return "\n".join(lines) + f"\n{note}"


# Lot phase P — Q15 : la phase P générale ne gère pas les périodes
_P_GENERAL_PERIOD_NOTE = (
    "\nPériode demandée non prise en charge : ces chiffres portent sur tout l'historique. "
    "Dis-le clairement à l'utilisateur."
)

# V141 A.3.1 BUG #4 — Phase G fallthrough silent failure (cas terrain #3 "Pru importe"
# 9/05 05:24 : msg ambigu détecté generation, Phase G fail silencieuse, leak Gemini).
# Injection contexte safe i18n quand Phase G attempted mais _generation_context vide.
_PHASE_G_FALLTHROUGH_CONTEXT = {
    "fr": (
        "[ERREUR GÉNÉRATION HYBRIDE]\n"
        "Le moteur HYBRIDE n'a pas pu générer de grille pour cette demande.\n"
        "IMPORTANT : Ne PAS inventer de numéros. Indique simplement qu'une "
        "erreur technique empêche la génération pour l'instant et propose à "
        "l'utilisateur de reformuler sa demande."
    ),
    "en": (
        "[HYBRIDE GENERATION ERROR]\n"
        "The HYBRIDE engine could not generate a grid for this request.\n"
        "IMPORTANT: Do NOT invent numbers. Simply state that a technical "
        "error prevents generation for now and suggest the user rephrase."
    ),
    "es": (
        "[ERROR GENERACIÓN HYBRIDE]\n"
        "El motor HYBRIDE no pudo generar una cuadrícula para esta solicitud.\n"
        "IMPORTANTE: NO inventes números. Indica simplemente que un error "
        "técnico impide la generación por ahora y propón al usuario reformular."
    ),
    "pt": (
        "[ERRO GERAÇÃO HYBRIDE]\n"
        "O motor HYBRIDE não conseguiu gerar uma grelha para este pedido.\n"
        "IMPORTANTE: NÃO inventes números. Indica simplesmente que um erro "
        "técnico impede a geração por enquanto e propõe ao utilizador reformular."
    ),
    "de": (
        "[FEHLER HYBRIDE-GENERIERUNG]\n"
        "Die HYBRIDE-Engine konnte für diese Anfrage keinen Tipp erstellen.\n"
        "WICHTIG: Erfinde KEINE Zahlen. Gib einfach an, dass ein technischer "
        "Fehler die Generierung derzeit verhindert, und schlage dem Benutzer "
        "vor, seine Anfrage anders zu formulieren."
    ),
    "nl": (
        "[FOUT HYBRIDE-GENERATIE]\n"
        "De HYBRIDE-engine kon geen rooster genereren voor dit verzoek.\n"
        "BELANGRIJK: Verzin GEEN nummers. Geef gewoon aan dat een technische "
        "fout de generatie momenteel verhindert en stel de gebruiker voor "
        "zijn verzoek te herformuleren."
    ),
}


def _phase_g_get_safe_fallthrough_context(
    generation_context: str, lang: str = "fr"
) -> str | None:
    """V141 A.3.1 BUG #4 — return safe i18n context if Phase G fell through silently.

    Args:
        generation_context: current `_generation_context` after Phase G try/except.
        lang: 6 langs i18n.

    Returns:
        Safe i18n context string if `generation_context` is empty (Phase G failed).
        None if `generation_context` is truthy (Phase G success — caller continues).
    """
    if generation_context:
        return None
    return _PHASE_G_FALLTHROUGH_CONTEXT.get(lang, _PHASE_G_FALLTHROUGH_CONTEXT["fr"])


# ═══════════════════════════════════════════════════════
# F05: Centralized timeout constants (seconds)
# ═══════════════════════════════════════════════════════

MAX_MESSAGE_LENGTH = 2000  # F12 V82: truncate user messages to limit Gemini token usage + regex cost

_TIMEOUTS = {
    "sql_generate": 10,
    "sql_execute": 5,
    "gemini_chat": 15,
    "gemini_stream": 15,
    "pitch_context": 30,
    "pitch_gemini": 15,
    "stats_analysis": 30,
    "enrichment": 20,
}


# ═══════════════════════════════════════════════════════
# F03 V74: shared config base — DRY for _build_loto_config / _build_em_config
# ═══════════════════════════════════════════════════════

# ═══════════════════════════════════════════════════════
# Lot 1.6.073 — garde « question sur un numéro » (audit étoiles / numéros 18/11, CE-1 et CE-2)
# ═══════════════════════════════════════════════════════
#
# La Phase 0-bis (prochain tirage) et la Phase T `latest` (dernier tirage) posent un bloc qui
# ne contient AUCUNE statistique de numéro ; posé, ce bloc fait sauter la Phase 1 et la Phase SQL.
# Quand la question vise un numéro, ces deux phases cèdent la main : Phase 1 (get_numero_stats)
# ou Phase SQL (has_data_signal). Fonction pure : ni base, ni réseau.
#
# Mot explicite de prochain tirage (6 langues) : la Phase 0-bis garde la main même si un numéro
# est cité. `_NEXT_KW_RE` (base_chat_detect_temporal.py:159-161) ne couvre ni « prochaine »,
# ni « próxima », ni « nächsten / nächster », ni « volgend » (\b après le radical) : motif dédié.
_NEXT_DRAW_KW_RE = re.compile(
    r"\b(?:prochaine?s?|next|pr[oó]xim[oa]s?|n[aä]chste[nrs]?|volgende?)\b", re.IGNORECASE)

# Mots de sortie / de statistique (6 langues) — critère (b), indispensable car detect_numero
# ne reconnaît que les formulations françaises (CE-3, hors lot).
_NUMBER_STAT_WORD_RE = re.compile(
    r"\b(?:"
    r"sortie?s?|derni[eè]re\s+fois"                    # FR
    r"|drawn|last\s+time|c[oa]me\s+out"                # EN
    r"|sali[oó]|salieron|[uú]ltima\s+vez"              # ES (+ PT « última vez »)
    r"|saiu|sa[ií]ram"                                 # PT
    r"|gezogen|zuletzt"                                # DE
    r"|getrokken|laatst"                               # NL
    r")\b",
    re.IGNORECASE,
)
_NUMBER_TOKEN_RE = re.compile(r"(?<![\d.,/:-])\b(\d{1,2})\b(?![.,/:-]?\d)")


def _number_question_guard(message: str, detect_numero_fn) -> str | None:
    """Lot 1.6.073 — la question vise-t-elle un numéro ?

    Retourne "a" si `detect_numero_fn(message)` renvoie un numéro, "b" si le message, dates
    masquées (`_mask_dates`), contient un mot de sortie / statistique ET un nombre de 1 à 50
    hors date, sinon None.
    """
    try:
        numero, _type = detect_numero_fn(message)
    except Exception:  # détecteur défaillant : on retombe sur le critère (b)
        numero = None
    if numero is not None:
        return "a"
    masked = _mask_dates(message or "")
    if not _NUMBER_STAT_WORD_RE.search(masked):
        return None
    if any(1 <= int(n) <= 50 for n in _NUMBER_TOKEN_RE.findall(masked)):
        return "b"
    return None


# ═══════════════════════════════════════════════════════
# Lot 1.6.065 — grille de l'historique (EVAL_H) et stats par numéro (bloc A)
# ═══════════════════════════════════════════════════════
#
# Blocs moteur côté serveur : ils n'existent que PENDANT le tour qui les pose
# (`_generation_context`, `_grid_fallback`, `enrichment_context`, `_chat_meta`).
# Rien n'est conservé d'un tour à l'autre : `history` est le texte renvoyé par le client
# (schemas.ChatMessage = role + content), nettoyé des tags ; chat_log ne garde qu'un
# aperçu de 500 caractères ; pas de Redis en prod (cache en mémoire par processus) ; le
# chatbot n'écrit jamais dans hybride_selection_history (Phase G, plus bas). Un « tour de
# génération » passé est donc RECONSTRUIT en rejouant la détection sur son message
# utilisateur (`_detect_generation` ou suite de génération).

_HISTORY_SCORE_RE = re.compile(r"(?<![\d.,])(\d{1,3})\s*/\s*100\b")


def _history_items(history) -> list[tuple[str, str]]:
    """(role, content) de l'historique (objets ChatMessage ou dicts)."""
    items = []
    for msg in history or []:
        role = getattr(msg, "role", None)
        content = getattr(msg, "content", None)
        if role is None and isinstance(msg, dict):
            role, content = msg.get("role"), msg.get("content")
        items.append((role, content or ""))
    return items


def _is_generation_turn(user_msg: str, cfg: dict) -> bool:
    """Le message utilisateur d'un tour passé a-t-il déclenché (ou prolongé) une génération ?"""
    return bool(cfg["detect_generation"](user_msg) or _is_generation_followup_text(user_msg))


def _find_last_exchange_grid(history, cfg: dict) -> dict | None:
    """Lot 1.6.065 D2 / A — grille du DERNIER échange, par priorité de source.

    (1) bloc posé par le code au tour courant : sans objet ici (aucune phase n'a tourné) ;
    (2) message UTILISATEUR du dernier échange contenant une grille → source « user » ;
    (3) message assistant d'un tour de génération reconstruit → source « engine_turn » ;
    (4) en dernier recours, texte libre du bot (peut être inventé, cf. 9403) → « bot_text ».
    Limité au dernier échange : « c'est bien ? » porte sur la grille qui vient d'être montrée.
    Retourne {numeros, secondary, source} ou None.
    """
    items = _history_items(history)
    i = len(items) - 1
    while i >= 0 and items[i][0] != "assistant":
        i -= 1
    if i < 0:
        return None
    j = i - 1
    while j >= 0 and items[j][0] != "user":
        j -= 1
    user_msg = items[j][1] if j >= 0 else ""
    if user_msg:
        nums, sec = cfg["detect_grille"](user_msg)
        if nums:
            return {"numeros": list(nums), "secondary": sec, "source": "user"}
    extract = cfg.get("extract_grids_from_text")
    grids = extract(items[i][1]) if extract else []
    if not grids:
        return None
    nums, sec = grids[-1]
    # Tour de génération reconstruit ET score cité possible pour le moteur (95/85/75/60/50) ;
    # un score impossible (82, 88… cas 9402 / 9403) trahit une grille inventée → « bot_text ».
    score_m = _HISTORY_SCORE_RE.search(items[i][1])
    score_ok = score_m is None or int(score_m.group(1)) in ENGINE_SCORES
    source = "engine_turn" if (user_msg and _is_generation_turn(user_msg, cfg) and score_ok) else "bot_text"
    return {"numeros": list(nums), "secondary": sec, "source": source}


def _engine_turn_grids(history, cfg: dict) -> list[tuple[frozenset, int | None]]:
    """Lot 1.6.065 C′ — grilles (et score cité) des tours de génération reconstruits.

    Sert à l'exception « rappel légitime » du contrôle 4. Fiabilité limitée : la grille vient
    du texte du bot de ce tour (aucun bloc moteur conservé côté serveur) ; le contrôle exige en
    plus un score possible pour le moteur (95/85/75/60/50).
    """
    extract = cfg.get("extract_grids_from_text")
    if not extract:
        return []
    out = []
    items = _history_items(history)
    for k, (role, content) in enumerate(items):
        if role != "assistant" or k == 0 or items[k - 1][0] != "user":
            continue
        if not _is_generation_turn(items[k - 1][1], cfg):
            continue
        score_m = _HISTORY_SCORE_RE.search(content)
        for nums, _sec in extract(content):
            out.append((frozenset(nums), int(score_m.group(1)) if score_m else None))
    return out


async def _grid_numbers_stats_context(cfg: dict, nums, secondary, lp: str) -> str:
    """Lot 1.6.065 A — bloc [STATS PAR NUMÉRO] d'une grille ('' si indisponible)."""
    fn = cfg.get("get_grid_numbers_stats")
    fmt = cfg.get("format_numbers_stats_context")
    if not fn or not fmt:
        return ""
    try:
        stats = await asyncio.wait_for(fn(nums, secondary), timeout=_TIMEOUTS["stats_analysis"])
    except Exception as e:
        logger.warning(f"{lp} STATS PAR NUMÉRO indisponibles: {e}")
        return ""
    return fmt(stats) if stats else ""


def _build_config_base(overrides: dict) -> dict:
    """Build config from game-specific overrides.

    Game-agnostic detectors (24 functions: _detect_insulte, _detect_compliment, etc.)
    are intentionally listed in each pipeline's overrides — NOT in this base dict —
    because existing tests patch them on the pipeline module (e.g.
    ``patch("services.chat_pipeline._detect_insulte")``).  Those patches only work
    when the config dict holds a reference to the pipeline-module binding, not
    to chat_pipeline_shared's copy.

    This function centralises the construction pattern and can hold truly shared
    non-callable defaults in the future.
    """
    return dict(overrides)


# ═══════════════════════════════════════════════════════
# F07 V98: Shared chat/stream handlers (DRY Loto/EM)
# ═══════════════════════════════════════════════════════


async def handle_chat_common(
    message: str, history: list, page: str, http_client, lang: str,
    prepare_context_fn, default_fallback: str, log_prefix: str, module: str,
    breaker, sponsor_kwargs: dict | None = None, *, traffic_source: str = "public",
) -> dict:
    """Shared handler for Loto and EM chat — returns dict(response, source, mode).

    F07 V98: factorises handle_chat / handle_chat_em into a single function.
    ``prepare_context_fn`` must accept (message, history, page, http_client, lang=lang,
    traffic_source=...) — 1.6.077 : étiquette rangée dans _chat_meta par _prepare_chat_context_base.
    Fallback is taken from ctx["fallback"] if present, else *default_fallback*.
    ``breaker`` is the circuit breaker instance (passed from caller for test patching).
    """
    early, ctx = await prepare_context_fn(message, history, page, http_client, lang=lang,
                                          traffic_source=traffic_source)
    if early:
        log_from_meta(early.get("_chat_meta"), module, lang, message,
                      early.get("response", ""))
        return early
    ctx["_http_client"] = http_client
    fallback = ctx.get("fallback", default_fallback)
    return await call_gemini_and_respond(
        ctx, fallback, log_prefix, module, lang, message, page,
        sponsor_kwargs=sponsor_kwargs, breaker=breaker,
    )


async def handle_stream_common(
    message: str, history: list, page: str, http_client, lang: str,
    prepare_context_fn, default_fallback: str, log_prefix: str, module: str,
    call_type: str, stream_fn, breaker, sponsor_kwargs: dict | None = None,
    *, traffic_source: str = "public",
) -> AsyncGenerator[str, None]:
    """Shared SSE streaming handler for Loto and EM chat — yields SSE event strings.

    F07 V98: factorises handle_chat_stream / handle_chat_stream_em.
    ``stream_fn`` and ``breaker`` are passed from caller for test patching.
    1.6.077 : traffic_source transmis à prepare_context_fn (rangé dans _chat_meta).
    """
    early, ctx = await prepare_context_fn(message, history, page, http_client, lang=lang,
                                          traffic_source=traffic_source)
    if early:
        log_from_meta(early.get("_chat_meta"), module, lang, message,
                      early.get("response", ""))
        yield sse_event({
            "chunk": early["response"], "source": early["source"],
            "mode": early["mode"], "is_done": True,
            "ai_generated": False,  # 1.6.080 (D17) — réponses courtes des phases (pools statiques), sans Gemini
        })
        return
    ctx["_http_client"] = http_client
    fallback = ctx.get("fallback", default_fallback)
    async for event in stream_and_respond(
        ctx, fallback, log_prefix, module, lang,
        message, page, call_type=call_type,
        sponsor_kwargs=sponsor_kwargs,
        stream_fn=stream_fn,
    ):
        yield event


# ═══════════════════════════════════════════════════════
# Phase SQL — Text-to-SQL block
# ═══════════════════════════════════════════════════════

async def run_text_to_sql(message, http_client, gem_api_key, history,
                          generate_sql_fn, validate_sql_fn, ensure_limit_fn,
                          execute_sql_fn, format_result_fn, max_per_session,
                          log_prefix, force_sql, has_data_signal_fn,
                          continuation_mode, enrichment_context,
                          lang="fr", sql_gen_kwargs=None, *,
                          failure_box: dict | None = None) -> tuple[str, str | None, str]:
    """
    Phase SQL block. Returns (enrichment_context, sql_query, sql_status).
    sql_gen_kwargs: extra kwargs for generate_sql_fn (e.g. lang for EM).
    failure_box (1.6.078, D6) : transmis à generate_sql_fn, qui y pose la cause d'un échec final
    sur 429 ("SqlVertex429") ; l'appelant la range dans _chat_meta (sql_error_cause).
    1.6.079 (D11) — les autres `ERROR` y posent aussi leur cause, sans écraser SqlVertex429 :
    EXEC_ERROR → SqlExecError, GEN_ERROR hors 429 → SqlGenError, RO_UNAVAILABLE → SqlRoUnavailable,
    TIMEOUT → SqlTimeout, autre exception → SqlError (is_error reste 0 : réponse finale normale).
    """
    if failure_box is None:
        failure_box = {}
    _sql_query = None
    _sql_status = "N/A"

    _skip_sql = not force_sql and not has_data_signal_fn(message)
    if _skip_sql:
        logger.info(f'{log_prefix} Skip Phase SQL — no data signal | question="{message[:60]}"')
    if continuation_mode or enrichment_context or _skip_sql:
        return enrichment_context, _sql_query, _sql_status

    # F02 V82: count actual SQL executions (not user messages) for rate-limit
    _sql_count = sum(
        1 for m in (history or [])
        if m.role == "assistant" and "[RÉSULTAT SQL]" in (m.content or "")
    )
    if _sql_count >= max_per_session:
        logger.warning("SQL limit reached: %d/%d for session", _sql_count, max_per_session)
        enrichment_context = _SQL_LIMIT_MESSAGES.get(lang, _SQL_LIMIT_MESSAGES["en"])
        return enrichment_context, _sql_query, "LIMIT"

    # Lot Gemini 1 G16 — SQL tenté (signal de données ou force_sql) puis en échec
    # (GEN_ERROR dont 429, TIMEOUT, EXEC_ERROR) : HYBRIDE le dit, aucun chiffre libre
    # (cas 8321, 8335, 8346). NO_SQL et REJECTED inchangés.
    _sql_unavailable = _SQL_UNAVAILABLE_GUARD + _SQL_UNAVAILABLE_MESSAGES.get(
        lang, _SQL_UNAVAILABLE_MESSAGES["en"])
    t0 = time.monotonic()
    try:
        kwargs = {"history": history}
        if sql_gen_kwargs:
            kwargs.update(sql_gen_kwargs)
        kwargs["failure_box"] = failure_box  # 1.6.078 (D6)
        sql_input = message[:_MAX_SQL_INPUT_LENGTH]
        # 1.6.078 (D4) — instant de départ du budget de relance 429 = celui du wait_for ci-dessous
        # (qui enveloppe TOUTE la génération : prompt, contexte, disjoncteur, appel(s) Vertex)
        kwargs["started_at"] = time.monotonic()
        sql = await asyncio.wait_for(
            generate_sql_fn(sql_input, http_client, gem_api_key, **kwargs),
            timeout=_TIMEOUTS["sql_generate"],
        )
        if sql and sql.strip().upper() != "NO_SQL" and validate_sql_fn(sql):
            _sql_query = sql
            sql = ensure_limit_fn(sql)
            rows = await asyncio.wait_for(execute_sql_fn(sql), timeout=_TIMEOUTS["sql_execute"])
            t_total = int((time.monotonic() - t0) * 1000)
            if rows is not None and len(rows) > 0:
                _sql_status = "OK"
                enrichment_context = format_result_fn(rows)
                logger.info(
                    f'{log_prefix} question="{message[:80]}" | '
                    f'sql="{sql[:120]}" | status=OK | '
                    f'rows={len(rows)} | time={t_total}ms'
                )
            elif rows is not None:
                _sql_status = "EMPTY"
                enrichment_context = "[RÉSULTAT SQL]\nAucun résultat trouvé pour cette requête."
                logger.info(
                    f'{log_prefix} question="{message[:80]}" | '
                    f'sql="{sql[:120]}" | status=EMPTY | '
                    f'rows=0 | time={t_total}ms'
                )
            else:
                _sql_status = "ERROR"
                failure_box.setdefault("cause", "SqlExecError")  # 1.6.079 (D11) — EXEC_ERROR
                enrichment_context = _sql_unavailable  # Lot Gemini 1 G16 (était « Aucun résultat »)
                logger.warning(
                    f'{log_prefix} question="{message[:80]}" | '
                    f'sql="{sql[:120]}" | status=EXEC_ERROR | '
                    f'time={t_total}ms'
                )
        elif sql and sql.strip().upper() == "NO_SQL":
            _sql_status = "NO_SQL"
            # 1.6.085 (PC-4) — SQL tenté sans donnée calculée : garde « aucune statistique inventée »
            # (PC-5 : cause SqlNoSqlCoerced posée par _guard_non_sql si la sortie a été convertie)
            enrichment_context = _SQL_NODATA_GUARDS.get(lang, _SQL_NODATA_GUARDS["en"])
            logger.info(
                f'{log_prefix} question="{message[:80]}" | '
                f'sql=NO_SQL | status=NO_SQL | '
                f'time={int((time.monotonic() - t0) * 1000)}ms'
            )
        elif sql:
            _sql_query = sql
            _sql_status = "REJECTED"
            # 1.6.085 (PC-5) — cause du rejet posée par le générateur ; repli SqlRejectedOther
            failure_box.setdefault("cause", failure_box.get("reject_cause") or "SqlRejectedOther")
            enrichment_context = _SQL_NODATA_GUARDS.get(lang, _SQL_NODATA_GUARDS["en"])  # 1.6.085 (PC-4)
            logger.warning(
                f'{log_prefix} question="{message[:80]}" | '
                f'sql="{sql[:120]}" | status=REJECTED | '
                f'time={int((time.monotonic() - t0) * 1000)}ms'
            )
        else:
            _sql_status = "ERROR"
            failure_box.setdefault("cause", "SqlGenError")  # 1.6.079 (D11) — GEN_ERROR hors 429 (SqlVertex429 gardé)
            enrichment_context = _sql_unavailable  # Lot Gemini 1 G16
            logger.warning(
                f'{log_prefix} question="{message[:80]}" | '
                f'status=GEN_ERROR | '
                f'time={int((time.monotonic() - t0) * 1000)}ms'
            )
    except ReadonlyPoolUnavailable:
        # 1.6.055: pool lecture seule absent → SQL genere refuse (jamais de repli en ecriture).
        # ENUM chat_log.sql_status : pas de nouvelle valeur sans migration → ERROR + marqueur log.
        _sql_status = "ERROR"
        failure_box.setdefault("cause", "SqlRoUnavailable")  # 1.6.079 (D11) — RO_UNAVAILABLE
        enrichment_context = _SQL_UNAVAILABLE_GUARD + _SQL_UNAVAILABLE_MESSAGES.get(
            lang, _SQL_UNAVAILABLE_MESSAGES["en"])
        logger.error(
            f'{log_prefix} question="{message[:80]}" | '
            f'status=RO_UNAVAILABLE — SQL généré refusé (pool lecture seule absent) | '
            f'time={int((time.monotonic() - t0) * 1000)}ms'
        )
    except asyncio.TimeoutError:
        _sql_status = "ERROR"
        failure_box.setdefault("cause", "SqlTimeout")  # 1.6.079 (D11) — TIMEOUT
        enrichment_context = _sql_unavailable  # Lot Gemini 1 G16
        logger.warning(
            f'{log_prefix} question="{message[:80]}" | '
            f'status=TIMEOUT | '
            f'time={int((time.monotonic() - t0) * 1000)}ms'
        )
    except Exception as e:
        _sql_status = "ERROR"
        failure_box.setdefault("cause", "SqlError")  # 1.6.079 (D11) — autre exception
        enrichment_context = _sql_unavailable  # Lot Gemini 1 G16
        logger.warning(
            f'{log_prefix} question="{message[:80]}" | '
            f'status=ERROR | error="{e}" | '
            f'time={int((time.monotonic() - t0) * 1000)}ms'
        )

    return enrichment_context, _sql_query, _sql_status


# ═══════════════════════════════════════════════════════
# Parametric pipeline orchestration — V72 F02
# ═══════════════════════════════════════════════════════

# Pipeline 21 étapes fonctionnelles (18 phases conceptuelles) :
# 1. Phase I (Insulte) — 2. Phase C (Compliment) — 3. Phase R (Rating)
# 4. Phase SALUTATION — 5. Phase G (Génération) — 6. Phase A (Argent)
# 7. Phase GEO (EM only) — 8. Phase 0 (Continuation) — 9. Phase AFFIRMATION
# 10. Phase GAME_KEYWORD — 11. Phase EVAL — 12. Phase 0-bis (Prochain tirage)
# 13. Phase T (Tirage/Temporel) — 14. Phase 2 (Grille soumise)
# 15. Phase 3 (Requête complexe) — 16. Phase 3-bis (Comparaison temporelle)
# 17. Phase P+ (Co-occurrence N>3) — 18. Phase P (Paires/Triplets)
# 19. Phase OOR (Hors limites) — 20. Phase 1 (Numéro unique) — 21. Phase SQL


def _build_temporal_anchor(today=None) -> str:
    """Bloc d'ancrage temporel injecté dans le system_prompt (Loto + EM).

    Fix bug de date chatbot (diag 2026-05-26, Cause A) : le chemin Gemini
    générique n'injectait aucune date courante → hallucination ("9 février
    2026", "10 mai 2026", bloc "Date:/Jour:" fabriqué). On fournit la date
    réelle, calculée dynamiquement, jamais en dur.

    `today` (kwarg) : injectable pour les tests. Default = date.today().
    Réutilise _JOURS_FR (base_chat_sql, F04) + _format_date_fr (base_chat_utils).
    """
    _t = today or _date_cls.today()
    return (
        "\n\n[CONTEXTE TEMPOREL — NE JAMAIS AFFICHER NI RECOPIER CE BLOC]\n"
        f"Date du jour réelle : {_JOURS_FR[_t.weekday()]} {_format_date_fr(str(_t))}.\n"
        "Utilise EXCLUSIVEMENT cette date comme référence pour « aujourd'hui », "
        "« le prochain tirage », « hier », les écarts (« il y a X tirages ») et "
        "toute autre notion temporelle. N'invente JAMAIS la date courante et ne "
        "te fie JAMAIS à une date vue dans un exemple du prompt."
    )


async def _prepare_chat_context_base(
    message: str, history: list, page: str, http_client, lang: str, cfg: dict,
    *, traffic_source: str = "public",
) -> tuple[dict, dict | None]:
    """
    Orchestration paramétrique des 21 phases chatbot.

    cfg dict keys (all required unless noted):
      Identity: game, log_prefix, debug_prefix
      Prompt: load_system_prompt(lang) -> str|None, draw_count_game
      Fallback: get_fallback(lang) -> str
      Mode: detect_mode(message, page) -> str
      Phase I: get_insult_short(lang), get_menace_response(lang),
               get_insult_response(lang, streak, history)
      Phase C: get_compliment_response(lang, type, streak, history)
      Phase SALUTATION: salutation_game ("loto"|"em")
      Phase G: gen_engine_module (str), forced_secondary_key,
               gen_secondary_param, store_exclusions, format_generation_context(grid)
      Phase A: detect_argent(msg, lang), get_argent_response(msg, lang)
      Phase GEO (optional): detect_country(msg), get_country_context(lang)
      Phase AFFIRMATION: affirmation_invitation (dict), game_keyword_invitation (dict)
      Phase EVAL: eval_game, secondary_field, format_grille_context(data),
                  analyze_grille_for_chat(nums, secondary, **kw), analyze_passes_lang
      Phase 0-bis: detect_prochain_tirage(msg), get_prochain_tirage() async
      Phase T: get_tirage_data(target) async, format_tirage_context(data),
               tirage_not_found (dict)
      Phase 2: detect_grille(msg), (reuses analyze_grille_for_chat + format_grille_context)
      Phase 3: detect_requete_complexe(msg), format_complex_context(intent, data),
               get_classement(type, tri, limit) async, get_comparaison(n1, n2, type) async,
               get_categorie(cat, type) async, get_comparaison_with_period(n1,n2,type,date) async,
               wants_both_fn(msg) (optional, EM only)
      Phase P: detect_triplets(msg), format_triplets_context(data),
               get_triplet_correlations(top_n) async,
               detect_paires(msg), format_pairs_context(data),
               get_pair_correlations(top_n) async,
               get_star_pair_correlations(top_n) async (optional),
               format_star_pairs_context(data) (optional)
      Phase OOR: detect_oor(msg), count_oor_streak(history),
                 get_oor_response(lang, num, type, streak)
      Phase 1: detect_numero(msg), get_numero_stats(num, type) async,
               format_stats_context(stats)
      Phase SQL: generate_sql, sql_log_prefix, sql_gen_kwargs(lang) (optional),
                 validate_sql, ensure_limit, execute_safe_sql, format_sql_result,
                 max_sql_per_session
      Final: build_session_context(history, message)
    """
    _t0 = time.monotonic()
    _lp = cfg["log_prefix"]

    # F12 V82: truncate oversized messages before detection (protects 186 regex + Gemini tokens)
    if len(message) > MAX_MESSAGE_LENGTH:
        logger.warning("%s Message truncated: %d chars → %d", _lp, len(message), MAX_MESSAGE_LENGTH)
        message = message[:MAX_MESSAGE_LENGTH]

    _fallback = cfg["get_fallback"](lang)
    mode = cfg["detect_mode"](message, page)

    # ── Chat Monitor: phase tracking ──
    _phase = "Gemini"
    _sql_query = None
    _sql_status = "N/A"
    _grid_count = 0
    _has_exclusions = False

    system_prompt = cfg["load_system_prompt"](lang)
    if not system_prompt:
        logger.error(f"{_lp} Prompt systeme introuvable")
        return {"response": _fallback, "source": "fallback", "mode": mode}, None

    # F02: inject dynamic draw count
    from services.chat_pipeline import _get_draw_count
    draw_count = await _get_draw_count(cfg["draw_count_game"])
    if draw_count and "{DRAW_COUNT}" in system_prompt:
        system_prompt = system_prompt.replace("{DRAW_COUNT}", str(draw_count))

    # ── F01 V74: Force language when lang != "fr" (Loto prompt is FR-only) ──
    if lang != "fr" and lang in _LANG_NAMES:
        system_prompt += (
            f"\n\n[LANGUE — RÈGLE OBLIGATOIRE]\n"
            f"Tu DOIS répondre UNIQUEMENT en {_LANG_NAMES[lang]}. "
            f"L'utilisateur parle {_LANG_NAMES[lang]}. "
            f"Ne réponds JAMAIS dans une autre langue."
        )

    # ── Ancrage temporel (date courante réelle) — fix bug date 2026-05-26 ──
    system_prompt += _build_temporal_anchor()

    # ── Anti-re-introduction ──
    system_prompt += ANTI_REINTRO_BLOCK

    # ── Lot 1.6.082 bis (D-1) — contestation de la méthode : détection UNE fois, ici, sur le message
    # d'origine (avant tout reroutage SQL) et l'historique brut du client. Fonction pure (motifs) ;
    # le bloc est ajouté au message utilisateur à l'assemblage, jamais à enrichment_context.
    _contest_lang = contest_lang(lang)
    _contest_message = message
    _contest = detect_contestation(message, _contest_lang, history)
    _contest_active = _contest in ("contestation", "relance")
    _contest_sql_skipped = False
    # ── Lot 1.6.083 (D083-3) — détresse cherchée dans les 6 langues (la langue du message peut différer de
    # celle du module : le Loto envoie « fr »), calculée AVANT la phase I. Si vraie (D083-7 (d), D083-8) : ni
    # phase I ni préfixe de réplique, ni sorties C, R, SALUTATION, OOR, A-L1 / A-L2 (A-L3, qui contient
    # l'aide, reste une sortie fixe), ni génération de grille ; le message va au modèle et le code ajoute la
    # ligne d'aide après sa réponse (chat_pipeline_gemini). Journal [DETRESSE] sans texte du message.
    _detresse = detect_detresse_any(message)
    _detresse_sql_skipped = False  # A bis-4

    # ── Contexte pédagogique ── (082 bis : retiré pour une contestation ou une relance)
    if not _contest_active and should_inject_pedagogical_context(message):
        system_prompt += PEDAGOGICAL_CONTEXT

    # V131.A migration ADC : Vertex AI utilise désormais Application Default
    # Credentials (cf. gemini_shared._get_client). Le gate GEM_API_KEY legacy
    # AI Studio a été retiré en Sprint A (2026-05-07). La variable est encore
    # propagée à `ctx["gem_api_key"]` (consommée par stream_gemini_chat /
    # _generate_sql / handle_pitch_common qui l'ignorent silencieusement
    # via `# noqa: F841` post V131.A/D — cleanup signature publique = Sprint B).
    gem_api_key = os.environ.get("GEM_API_KEY") or os.environ.get("GEMINI_API_KEY")

    # A bis-3 — lang : langue du module (contest_lang), pour garder les contestations prioritaires de l'historique
    contents, history = build_gemini_contents(
        history, message, cfg["detect_insulte"], fallback_texts=(_fallback,), lang=_contest_lang)

    def _meta(**extra):
        # 1.6.077 — traffic_source : étiquette non identifiante posée par la route (jamais l'IP)
        # 1.6.083 — detresse : non persisté (log_from_meta ne lit pas cette clé)
        return {"phase": _phase, "t0": _t0, "lang": lang, "traffic_source": traffic_source,
                "detresse": _detresse, **extra}

    def _early(response, source, **extra_meta):
        if _detresse:  # Lot 1.6.083 — sortie fixe en détresse (A-L3 en pratique) : aucune ligne ajoutée
            logger.info(
                "[DETRESSE] game=%s lang=%s route=%s aide_ajoutee=0 dedup=%d",
                cfg.get("game", "loto"), lang, _phase,
                int(help_present(response, cfg.get("game", "loto"), lang)),
            )
        return {"response": response, "source": source, "mode": mode,
                "_chat_meta": _meta(**extra_meta)}, None

    # ── Phase I : Détection d'insultes / agressivité ──
    # Lot 1.6.083 — D083-3 : pas de phase I en détresse. D083-4 : la contestation passe en priorité quand
    # TOUS les mots d'insulte du message sont aussi des mots de critique (aucune menace, aucune phrase
    # insultante) et que detect_contestation vaut « contestation » : pas de phase I, bloc injecté.
    # A bis-3 : une seule fonction (is_priority_contest), la même que pour l'historique et la série.
    _insult_prefix = ""
    _insult_type = None if _detresse else cfg["detect_insulte"](message)
    if _insult_type == "directe" and is_priority_contest(message, _contest_lang):
        _insult_type = None
        logger.info(f"{_lp} Lot 1.6.083 : contestation prioritaire (mots d'insulte = mots de critique)")
    if _insult_type:
        _insult_streak = cfg["count_insult_streak"](history, lang=_contest_lang)
        _has_question = (
            '?' in message
            or bool(re.search(r'\b\d{1,2}\b', message))
            or any(kw in message.lower() for kw in _QUESTION_KEYWORDS_INSULT)
        )
        if _has_question:
            _insult_prefix = cfg["get_insult_short"](lang)
            logger.info(f"{_lp} Insulte + question (type={_insult_type}, streak={_insult_streak})")
        else:
            _phase = "I"
            if _insult_type == "menace":
                _insult_resp = cfg["get_menace_response"](lang)
            else:
                _insult_resp = cfg["get_insult_response"](lang, _insult_streak, history)
            logger.info(f"{_lp} Insulte detectee (type={_insult_type}, streak={_insult_streak})")
            return _early(_insult_resp, "hybride_insult")

    # ── Phase C : Détection de compliments ── (1.6.083 : neutralisée en détresse)
    if not _insult_prefix and not _detresse:
        _compliment_type = cfg["detect_compliment"](message)
        if _compliment_type:
            _has_question_c = (
                '?' in message
                or bool(re.search(r'\b\d{1,2}\b', message))
                or any(kw in message.lower() for kw in _QUESTION_KEYWORDS_COMPLIMENT)
            )
            if not _has_question_c:
                _phase = "C"
                _comp_streak = cfg["count_compliment_streak"](history)
                _comp_resp = cfg["get_compliment_response"](lang, _compliment_type, _comp_streak, history)
                logger.info(f"{_lp} Compliment detecte (type={_compliment_type}, streak={_comp_streak})")
                return _early(_comp_resp, "hybride_compliment")
            else:
                logger.info(f"{_lp} Compliment + question (type={_compliment_type}), passage au flow normal")

    # ── Phase R : Détection intention de noter le site ── (1.6.083 : neutralisée en détresse)
    if not _detresse and cfg["detect_site_rating"](message):
        _phase = "R"
        logger.info(f"{_lp} Site rating intent detected (lang={lang})")
        return _early(cfg["get_site_rating_response"](lang), "hybride_rating_invite")

    # ── Phase SALUTATION : Salutation initiale sans historique ── (1.6.083 : neutralisée en détresse)
    if not _detresse and (not history or len(history) <= 1):
        if cfg["detect_salutation"](message):
            _phase = "SALUTATION"
            _sal_resp = cfg["get_salutation_response"](cfg["salutation_game"], lang)
            logger.info(f"{_lp} Salutation detectee — court-circuit Phase SALUTATION (lang={lang})")
            return _early(_sal_resp, "hybride_salutation")

    # ── Phase G : Détection génération de grille ──
    _generation_context = ""
    _grid_fallback = ""               # Lot Gemini 1 G5 — repli déterministe si Gemini échoue
    _phase_g_attempted = False        # V141 A.3.1 BUG #4 — observability flag
    _phase_g_error_label = ""         # V141 A.3.1 BUG #4 — telemetry label
    # Lot 1.6.065 D1 — « encore une grille », « une autre »… après un tour de génération :
    # Phase G avec le mode, le nombre de grilles et les contraintes de la demande d'origine
    # (un mode ou un nombre explicites dans le message courant priment).
    # Lot 1.6.083 (D083-8) — détresse : aucune grille générée (le message va au modèle, puis la ligne d'aide).
    _gen_source = message if cfg["detect_generation"](message) else None
    if _detresse:
        if _gen_source is not None:
            logger.info(f"{_lp} Lot 1.6.083 : detresse, generation de grille non lancee")
        _gen_source = None
    elif _gen_source is None:
        _followup_fn = cfg.get("detect_generation_followup", _detect_generation_followup)
        _gen_source = _followup_fn(message, history, game=cfg.get("game", "loto"))
        if _gen_source:
            logger.info(
                f"{_lp} GEN_FOLLOWUP: \"{message[:60]}\" → demande d'origine \"{_gen_source[:60]}\""
            )
    if _gen_source:
        _phase_g_attempted = True
        _phase = "G"
        try:
            _gen_mod = importlib.import_module(cfg["gen_engine_module"])
            _gen_fn = _gen_mod.generate_grids
            _gen_mode = cfg["detect_generation_mode"](message)
            if _gen_source is not message and _gen_mode == "balanced":
                _gen_mode = cfg["detect_generation_mode"](_gen_source)
            if _gen_source is message:
                _grid_count = cfg["extract_grid_count"](message)
            else:
                # Phase 1-bis : singulier → 1 ; répétition nue → nombre d'origine ; nombre explicite → ce nombre
                _grid_count = _followup_grid_count(message, cfg["extract_grid_count"](_gen_source))
            _forced = cfg["extract_forced_numbers"](_gen_source, game=cfg["game"])
            _exclusions = cfg["extract_exclusions"](_gen_source)
            _has_exclusions = bool(_exclusions and any(_exclusions.values()))
            if _forced.get("error"):
                _generation_context = f"[ERREUR GÉNÉRATION] {_forced['error']}"
                logger.info(f"{_lp} Phase G — erreur contrainte: {_forced['error']}")
            else:
                # Decay state: load before generation (best-effort)
                _decay = None
                _brake_balls = None
                _brake_secondary = None
                _game_name = "euromillions" if cfg.get("game") == "em" else "loto"
                try:
                    import db_cloudsql as _db
                    async with _db.get_connection() as _dconn:
                        _decay = await get_decay_state(_dconn, _game_name, "ball")
                        # V110: load persistent brake maps READ-ONLY (invariant V94 extended).
                        # Chatbot NEVER writes to hybride_selection_history.
                        try:
                            _gen_mod_for_cfg = importlib.import_module(cfg["gen_engine_module"])
                            _engine_cfg = _gen_mod_for_cfg._engine.cfg
                            if getattr(_engine_cfg, "saturation_persistent_enabled", False):
                                from services.selection_history import get_persistent_brake_map
                                from config.games import get_next_draw_date_db_aware, ValidGame
                                _game_enum = (ValidGame.euromillions if _game_name == "euromillions"
                                              else ValidGame.loto)
                                # V137.C: BDD-aware (utilise _dconn déjà ouverte L700)
                                _next_date = await get_next_draw_date_db_aware(_game_enum, _dconn)
                                _sec_type = "star" if _game_name == "euromillions" else "chance"
                                _brake_balls = await get_persistent_brake_map(
                                    _dconn, _game_name, _next_date, "ball", _engine_cfg,
                                )
                                _brake_secondary = await get_persistent_brake_map(
                                    _dconn, _game_name, _next_date, _sec_type, _engine_cfg,
                                )
                        except Exception:
                            logger.debug(f"{_lp} persistent brake load failed — generating without")
                except Exception:
                    logger.warning(f"{_lp} Decay state load failed — generating without decay", exc_info=True)

                _gen_kwargs = {
                    "n": _grid_count, "mode": _gen_mode, "lang": lang,
                    "forced_nums": _forced["forced_nums"] or None,
                    cfg["gen_secondary_param"]: _forced[cfg["forced_secondary_key"]] or None,
                    # DESIGN DECISION: anti_collision=True hardcode pour le chatbot.
                    # Le chatbot optimise l'UX (eviter les numeros superstitieux partages).
                    # L'API laisse le choix a l'utilisateur (default=False, opt-in via query param).
                    # Voir audit 360° Engine HYBRIDE F03 — 01/04/2026.
                    "anti_collision": True,
                    "decay_state": _decay,
                    # V110: persistent brake (read-only, no write from chatbot)
                    "persistent_brake_map": _brake_balls or None,
                    "persistent_brake_map_secondary": _brake_secondary or None,
                }
                if any((_exclusions or {}).values()):
                    _gen_kwargs["exclusions"] = _exclusions
                _gen_result = await asyncio.wait_for(_gen_fn(**_gen_kwargs), timeout=_TIMEOUTS["stats_analysis"])
                if _gen_result and _gen_result.get("grids"):
                    _grids = _gen_result["grids"][:_grid_count]
                    _active_excl = _exclusions if any((_exclusions or {}).values()) else None
                    if len(_grids) == 1:
                        _grids[0]["mode"] = _gen_mode
                        if cfg.get("store_exclusions") and _active_excl:
                            _grids[0]["exclusions"] = _active_excl
                        _generation_context = cfg["format_generation_context"](_grids[0])
                    else:
                        _parts = []
                        for idx, _grid in enumerate(_grids, 1):
                            _grid["mode"] = _gen_mode
                            if cfg.get("store_exclusions") and _active_excl:
                                _grid["exclusions"] = _active_excl
                            _parts.append(f"--- Grille {idx}/{len(_grids)} ---\n" + cfg["format_generation_context"](_grid))
                        _generation_context = "\n\n".join(_parts)
                    _grid_fallback = _format_grid_fallback(_grids, cfg.get("game", "loto"), lang)
                    _sec_val = _forced[cfg["forced_secondary_key"]]
                    logger.info(
                        f"{_lp} Phase G — {len(_grids)} grille(s) generee(s) mode={_gen_mode} "
                        f"forced={_forced['forced_nums']} {cfg['forced_secondary_key']}={_sec_val}"
                    )
                    # V94 hotfix: decay write removed from chatbot pipeline.
                    # Decay state is now updated ONLY when a new real draw is imported
                    # (via check_and_update_decay or admin route). Chatbot is READ-ONLY.
                else:
                    # V141 A.3.1 BUG #4 — engine retourne None ou grids vides (cas 4)
                    _phase_g_error_label = "no_grids"
        except asyncio.TimeoutError:
            # V141 A.3.1 BUG #4 — timeout sur _gen_fn (cas 3)
            _phase_g_error_label = "engine_timeout"
            logger.warning(f"{_lp} Phase G timeout")
        except Exception as e:
            # V141 A.3.1 BUG #4 — import/extract error ou engine exception (cas 1+2)
            _phase_g_error_label = "engine_error"
            logger.warning(f"{_lp} Phase G erreur: {e}")

        # V141 A.3.1 BUG #4 — safe fallback if Phase G attempted but failed silently
        _safe_fallthrough = _phase_g_get_safe_fallthrough_context(_generation_context, lang)
        if _safe_fallthrough:
            _generation_context = _safe_fallthrough
            if not _phase_g_error_label:
                _phase_g_error_label = "unknown"
            logger.warning(
                f"{_lp} [V141 A.3.1] Phase G fallthrough: error={_phase_g_error_label} | "
                f'question="{message[:80]}"'
            )

    # ── V141 A.4 UX Fix 2 : Phase OUT_OF_SCOPE_LOTTERY (loteries étrangères) ──
    # Pre-empt Phase A pour éviter faux positifs argent sur questions de
    # loteries étrangères (senloto/lonase/powerball/...). Cas terrain
    # 12/05/2026 22:33-22:35 user sénégalais "senloto jackpot lonase Sénégal"
    # matchait Phase A via "jackpot" → réponse inadaptée "argent c'est pas mon rayon".
    # Cross-sell module-aware : EM↔Loto redirige vers le module dédié LotoIA.
    # Response = None signifie "match = jeu courant" (own game same-module) → fall through.
    # Lot 1.6.083 (A bis-2) — en détresse, aucune sortie fixe sauf A-L3 : OUT_OF_SCOPE_LOTTERY, REFUS,
    # AFFIRMATION_SANS_CONTEXTE, GAME_KEYWORD et P+ sont neutralisées (le message va au modèle, puis l'aide).
    _foreign_lottery_fn = cfg.get("detect_foreign_lottery")
    if _foreign_lottery_fn and not _detresse:
        _foreign_lottery_match = _foreign_lottery_fn(message)
        if _foreign_lottery_match:
            _current_module = "em" if cfg.get("game") == "em" else "loto"
            _ol_resp_fn = cfg.get("get_foreign_lottery_response")
            if _ol_resp_fn:
                _ol_resp = _ol_resp_fn(_foreign_lottery_match, lang, _current_module)
                if _ol_resp:  # None = same-module match (own game) → fall through pipeline
                    _phase = "OUT_OF_SCOPE_LOTTERY"
                    if _insult_prefix:
                        _ol_resp = _insult_prefix + "\n\n" + _ol_resp
                    logger.info(
                        f"{_lp} V141 A.4 OUT_OF_SCOPE_LOTTERY: \"{_foreign_lottery_match}\" "
                        f"(lang={lang}, module={_current_module})"
                    )
                    return _early(_ol_resp, "hybride_foreign_lottery")

    # ── Phase A : Détection argent / gains / paris ──
    # F02 V84: skip Phase A if message contains a user grid — Phase EVAL handles it
    _has_grid_eval = cfg["detect_grid_evaluation"](message, game=cfg["eval_game"])
    # Lot 1.6.083 (D083-5, D083-7 (d)) — en détresse, la réponse est L3 (aide) et reste une sortie fixe ;
    # une réponse sans aide (A-L1 / A-L2) est neutralisée : le message va au modèle.
    if cfg["detect_argent"](message, lang) and not _has_grid_eval:
        _argent_resp = cfg["get_argent_response"](message, lang)
        if _detresse and not help_present(_argent_resp, cfg.get("game", "loto"), lang):
            logger.info(f"{_lp} Lot 1.6.083 : detresse, Phase A sans aide neutralisee")
        else:
            _phase = "A"
            if _insult_prefix:
                _argent_resp = _insult_prefix + "\n\n" + _argent_resp
            logger.info(f"{_lp} Argent detecte — court-circuit Phase A (lang={lang})")
            return _early(_argent_resp, "hybride_argent")

    # ── Phase GEO : Détection pays (EM only) ──
    _country_context = ""
    _detect_country_fn = cfg.get("detect_country")
    if _detect_country_fn and _detect_country_fn(message):
        _phase = "GEO"
        _country_context = cfg["get_country_context"](lang)
        logger.info(f"{_lp} Phase GEO — pays detecte, contexte injecte (lang={lang})")

    # ── Phase 0 : Continuation contextuelle ──
    _continuation_mode = False
    _enriched_message = None
    _sql_reroute_applied = False  # V125 Sous-phase 2 Volet B

    if cfg["is_short_continuation"](message) and history:
        # V125 Sous-phase 2 Volet B: avant d'activer continuation_mode, tester
        # si le dernier message assistant propose une action SQL-évocatrice
        # (cas log #2093 : "Tu veux connaître son historique complet ?").
        # Si oui, reformuler message en requête explicite et laisser le
        # pipeline normal activer Phase SQL via `_sql_reroute_applied → force_sql`.
        _reroute_fn = cfg.get("sql_continuation_reroute")
        _reroute = _reroute_fn(history, lang) if _reroute_fn else None
        if _reroute:
            _old_message = message
            message = _reroute
            _sql_reroute_applied = True
            logger.info(
                f"{_lp} V125 SQL-continuation reroute: \"{_old_message[:80]}\" → "
                f"\"{message[:80]}\" (lang={lang})"
            )
        else:
            _enriched_message = cfg["enrich_with_context"](message, history)
            if _enriched_message != message:
                _continuation_mode = True
                _phase = "0"
                logger.info(
                    f"{_lp} Reponse courte detectee: \"{message[:80]}\" → enrichissement contextuel"
                )

    # V126 L13 Volet B' : USER direct avec SQL-keyword (pas une affirmation courte).
    # Déclenche force_sql sans réécrire le message (la présence du keyword
    # dans le texte original suffit à Gemini SQL generator + has_data_signal).
    # Complémentaire au Volet B V125 (qui exige affirmation post-proposition).
    if not _sql_reroute_applied and not _continuation_mode:
        _user_sql_fn = cfg.get("is_user_sql_request")
        if _user_sql_fn and _user_sql_fn(message, lang):
            _sql_reroute_applied = True
            logger.info(
                f"{_lp} V126 L13 USER-direct SQL reroute: "
                f"\"{message[:60]}\" (lang={lang})"
            )

    # ── Phase REFUS : refus simple → court-circuit Python (V98c) ──
    # Conditions : (1) pas déjà en continuation, (2) refus simple, (3) historique ≥ 2
    if not _detresse and not _continuation_mode and cfg["is_refusal"](message) and len(history) >= 2:
        _phase = "REFUS"
        _resp = cfg["get_refusal_response"](lang)
        if _insult_prefix:
            _resp = _insult_prefix + "\n\n" + _resp
        logger.info(f"{_lp} Phase REFUS — refus simple detecte: \"{message[:80]}\" (lang={lang})")
        return _early(_resp, "hybride_refusal")

    # ── Phase AFFIRMATION : affirmation simple ──
    if not _continuation_mode and cfg["is_affirmation_simple"](message):
        if history and len(history) >= 2:
            _enriched_message = cfg["enrich_with_context"](message, history)
            if _enriched_message != message:
                _continuation_mode = True
                _phase = "AFFIRMATION"
                logger.info(
                    f"{_lp} Affirmation simple avec contexte: \"{message[:80]}\" "
                    f"→ enrichissement contextuel (lang={lang})"
                )
        if not _continuation_mode and not _detresse:  # 1.6.083 (A bis-2) : neutralisée en détresse
            _phase = "AFFIRMATION_SANS_CONTEXTE"
            _resp = cfg["affirmation_invitation"].get(lang, cfg["affirmation_invitation"]["fr"])
            if _insult_prefix:
                _resp = _insult_prefix + "\n\n" + _resp
            logger.info(f"{_lp} AFFIRMATION_SANS_CONTEXTE \"{message[:80]}\" (lang={lang})")
            return _early(_resp, "hybride_affirmation")

    # V131.F — Truncation agressive en mode continuation (Phase 0 OU
    # AFFIRMATION enriched). Rebuild `contents` à partir des 8 derniers
    # messages au lieu des 20 standards. Économie ~30-40% tokens input
    # → réduit latence sur réponses courtes ("oui", "ok"). N'affecte pas
    # les autres phases qui dépendent de `history` complet (anti-reintro,
    # sponsor rotation, build_session_context — utilisent `history` direct).
    if _continuation_mode:
        contents, _ = build_gemini_contents(
            history, message, cfg["detect_insulte"],
            max_messages=_MAX_HISTORY_MESSAGES_CONTINUATION,
            fallback_texts=(_fallback,), lang=_contest_lang,  # 1.6.083 (A bis-3)
        )
        logger.info(
            f"{_lp} V131.F continuation truncation: {len(history)} msgs → "
            f"max {_MAX_HISTORY_MESSAGES_CONTINUATION}"
        )

    # ── Phase GAME_KEYWORD : mot-clé jeu seul ──
    if not _detresse and not _continuation_mode and cfg["detect_game_keyword_alone"](message):  # A bis-2
        _phase = "GAME_KEYWORD"
        _resp = cfg["game_keyword_invitation"].get(lang, cfg["game_keyword_invitation"]["fr"])
        if _insult_prefix:
            _resp = _insult_prefix + "\n\n" + _resp
        logger.info(f"{_lp} GAME_KEYWORD Mot-cle jeu seul: \"{message[:80]}\" (lang={lang})")
        return _early(_resp, "hybride_game_keyword")

    enrichment_context = ""

    # ── Phase EVAL : Évaluation grille soumise ──
    # Lot 1.6.065 D2 — EVAL_H : question d'avis SANS numéros (« c'est bien ? ») → grille du
    # dernier échange (`_find_last_exchange_grid`), même analyse + bloc [STATS PAR NUMÉRO].
    if not _generation_context:
        _eval_result = cfg["detect_grid_evaluation"](message, game=cfg["eval_game"])
        _eval_source = "message"
        _opinion_fn = cfg.get("detect_opinion_followup", _detect_opinion_followup)
        if not _eval_result and not _continuation_mode and _opinion_fn(message):
            _hist_grid = _find_last_exchange_grid(history, cfg)
            if _hist_grid:
                _eval_result = {"numeros": _hist_grid["numeros"],
                                cfg["secondary_field"]: _hist_grid["secondary"]}
                _eval_source = _hist_grid["source"]
        if _eval_result:
            _phase = "EVAL" if _eval_source == "message" else "EVAL_H"
            try:
                _eval_nums = _eval_result["numeros"]
                _eval_secondary = _eval_result.get(cfg["secondary_field"])
                _analyze_kw = {}
                if cfg.get("analyze_passes_lang"):
                    _analyze_kw["lang"] = lang
                grille_analysis = await asyncio.wait_for(
                    cfg["analyze_grille_for_chat"](_eval_nums, _eval_secondary, **_analyze_kw),
                    timeout=_TIMEOUTS["stats_analysis"],
                )
                if grille_analysis:
                    enrichment_context = cfg["format_grille_context"](grille_analysis)
                    if _eval_source == "message":
                        enrichment_context = enrichment_context.replace(
                            "[ANALYSE DE GRILLE",
                            "[ÉVALUATION GRILLE UTILISATEUR",
                        )
                        logger.info(
                            f"{_lp} Phase EVAL — grille utilisateur evaluee: "
                            f"{_eval_nums} {cfg['secondary_field']}={_eval_secondary}"
                        )
                    else:
                        logger.info(
                            f"{_lp} EVAL_FROM_HISTORY: source={_eval_source} "
                            f"grille={_eval_nums} {cfg['secondary_field']}={_eval_secondary} "
                            f"question=\"{message[:60]}\""
                        )
                    _stats_ctx = await _grid_numbers_stats_context(cfg, _eval_nums, _eval_secondary, _lp)
                    if _stats_ctx:
                        enrichment_context = f"{enrichment_context}\n\n{_stats_ctx}"
            except Exception as e:
                logger.warning(f"{_lp} Phase {_phase} erreur: {e}")

    # Phase 0-bis : prochain tirage
    # Lot 1.6.073 — question sur un numéro (sans mot « prochain ») : 0-bis cède la main
    # (Phase 1 ou Phase SQL), son bloc ne contient aucune statistique de numéro (CE-1).
    _zero_bis = not _continuation_mode and cfg["detect_prochain_tirage"](message)
    if _zero_bis and not _NEXT_DRAW_KW_RE.search(message):
        _guard = _number_question_guard(message, cfg["detect_numero"])
        if _guard:
            _zero_bis = False
            logger.info(f"{_lp} Lot 1.6.073 garde numero : Phase 0-bis neutralisee (critere {_guard})")
    if _zero_bis:
        _phase = "0-bis"
        try:
            tirage_ctx = await asyncio.wait_for(cfg["get_prochain_tirage"](), timeout=_TIMEOUTS["stats_analysis"])
            if tirage_ctx:
                enrichment_context = tirage_ctx
                logger.info(f"{_lp} Prochain tirage injecte")
        except Exception as e:
            logger.warning(f"{_lp} Erreur prochain tirage: {e}")

    # V141 A.4 Patch V131.G-bis Fix B-bis — court-circuit Phase T quand Phase G
    # a déjà détecté un intent de génération + le message contient un weekday relatif.
    # Cause racine cas terrain prod 18/05 11:34 (revision hybride-api-eu-00867-cpd) :
    # combo Phase G + Phase T weekday-relatif PASSÉ (`_detect_tirage` résout
    # "mercredi" → 13/05 passé) → `[TIRAGE passé]` injecté + V131.G strip
    # `[GRILLE GÉNÉRÉE]` → Gemini ne voit que tirage passé + question gen →
    # hallucine prédiction fraîche → Check 1 `HALLUCINATION_INVENTED` bloque.
    # Solution : si Phase G attempted + weekday relatif → Phase G porte seule
    # la réponse (pas de `[TIRAGE passé]` injecté). Cas legitime "résultats du
    # tirage de mercredi dernier" préservé car `detect_generation` ne match pas.
    # Lot Gemini 1 G12a — idem pour une génération datée sans mot-clé de tirage
    # (« 5 grilles … du 23 octobre 2026 » : la date complète suffit désormais à la Phase T)
    _skip_phase_t_for_gen_intent = _phase_g_attempted and (
        _is_relative_weekday(message, lang) or not _has_tirage_keyword(message)
    )
    if _skip_phase_t_for_gen_intent:
        logger.info(
            f"{_lp} [V131.G-bis] Skip Phase T (weekday relatif + intent generation, lang={lang})"
        )

    # Phase T — Tirage spécifique / requête temporelle complexe
    if not _continuation_mode and not enrichment_context and not _skip_phase_t_for_gen_intent:
        tirage_target = cfg["detect_tirage"](message)
        # Lot 1.6.073 — cible `latest` + question sur un numéro (« dernière sortie du 4 »,
        # « last drawn ») : le bloc du dernier tirage ne contient pas les statistiques du numéro
        # (CE-2). Une cible datée n'est jamais neutralisée.
        if tirage_target == "latest":
            _guard = _number_question_guard(message, cfg["detect_numero"])
            if _guard:
                tirage_target = None
                logger.info(f"{_lp} Lot 1.6.073 garde numero : Phase T latest neutralisee (critere {_guard})")
        if tirage_target is not None:
            _phase = "T"
            try:
                tirage_data = await asyncio.wait_for(
                    cfg["get_tirage_data"](tirage_target), timeout=_TIMEOUTS["stats_analysis"]
                )
                if tirage_data:
                    enrichment_context = cfg["format_tirage_context"](tirage_data)
                    # V96: Append single-date guard if message may contain other dates
                    _tirage_date_fr = _format_date_fr(str(tirage_data['date']))
                    _guard_tpl = _TIRAGE_SINGLE_DATE_GUARD.get(lang, _TIRAGE_SINGLE_DATE_GUARD["fr"])
                    enrichment_context += _guard_tpl.format(date=_tirage_date_fr)
                    logger.info(f"{_lp} Tirage injecte: {tirage_data['date']}")
                elif tirage_target != "latest":
                    date_fr = _format_date_fr(str(tirage_target))
                    # V141 A.3 — Distinguish future draw vs past missing data.
                    # Defense in depth : si game_enum absent (cfg legacy), tombe en `else`
                    # → comportement V99 préservé (tirage_not_found inchangé).
                    _game_enum = cfg.get("game_enum")
                    _is_future = False
                    _is_draw = False
                    if _game_enum is not None and isinstance(tirage_target, _date_cls):
                        from config.games import _is_draw_day, _is_target_in_future
                        _is_future = _is_target_in_future(_game_enum, tirage_target)
                        _is_draw = _is_draw_day(_game_enum, tirage_target)
                    if _is_future and _is_draw:
                        _tpl = cfg["draw_pending_cta"].get(lang, cfg["draw_pending_cta"]["fr"])
                        enrichment_context = _tpl.format(date=date_fr)
                        logger.info(f"{_lp} V141 A.3 Phase T future+draw_day, CTA pending: {tirage_target}")
                    elif _is_future:
                        _tpl = cfg["no_draw_this_day"].get(lang, cfg["no_draw_this_day"]["fr"])
                        enrichment_context = _tpl.format(date=date_fr)
                        logger.info(f"{_lp} V141 A.3 Phase T future+no_draw_day, CTA: {tirage_target}")
                    else:
                        _tpl = cfg["tirage_not_found"].get(lang, cfg["tirage_not_found"]["fr"])
                        enrichment_context = _tpl.format(date=date_fr)
                        logger.info(f"{_lp} Tirage introuvable pour: {tirage_target}")
            except Exception as e:
                logger.warning(f"{_lp} Erreur tirage: {e}")
                # V96: Inject error guard to prevent Gemini from inventing numbers
                if not enrichment_context:
                    enrichment_context = _TIRAGE_ERROR_GUARD.get(lang, _TIRAGE_ERROR_GUARD["fr"])

    # V125 Sous-phase 2 Volet B: reroute SQL-continuation force Phase SQL
    # (contourne Phase 1 qui capturerait le numéro inclus dans la reformulation).
    force_sql = _sql_reroute_applied or (
        not _continuation_mode and not enrichment_context and cfg["has_temporal_filter"](message)
    )
    if force_sql:
        if _sql_reroute_applied:
            logger.info(f"{_lp} V125 SQL-reroute force Phase SQL (bypass Phase 1)")
        else:
            logger.info(f"{_lp} Filtre temporel detecte, force Phase SQL")

    # Phase 2 : detection de grille
    grille_nums, grille_secondary = (None, None) if _continuation_mode else cfg["detect_grille"](message)
    if not force_sql and not enrichment_context and grille_nums is not None:
        _phase = "2"
        try:
            _analyze_kw = {}
            if cfg.get("analyze_passes_lang"):
                _analyze_kw["lang"] = lang
            grille_result = await asyncio.wait_for(
                cfg["analyze_grille_for_chat"](grille_nums, grille_secondary, **_analyze_kw),
                timeout=_TIMEOUTS["stats_analysis"],
            )
            if grille_result:
                enrichment_context = cfg["format_grille_context"](grille_result)
                logger.info(f"{_lp} Grille analysee: {grille_nums} {cfg['secondary_field']}={grille_secondary}")
                # Lot 1.6.065 A — stats par numéro de la grille saisie
                _stats_ctx = await _grid_numbers_stats_context(cfg, grille_nums, grille_secondary, _lp)
                if _stats_ctx:
                    enrichment_context = f"{enrichment_context}\n\n{_stats_ctx}"
        except Exception as e:
            logger.warning(f"{_lp} Erreur analyse grille: {e}")

    # Phase 3 : requete complexe
    if not _continuation_mode and not force_sql and not enrichment_context:
        intent = cfg["detect_requete_complexe"](message)
        # Lot 1.6.074 CF-3 — « top 5 des paires » : un classement qui porte sur des paires ou des
        # triplets cède la main à la Phase P (ou P-exact), Loto et EM. Comparaison et catégorie inchangées.
        if intent and intent["type"] == "classement" and (
            cfg["detect_paires"](message) or cfg["detect_triplets"](message)
        ):
            logger.info(f"{_lp} Lot 1.6.074 Phase 3 classement cede a la Phase P (paires / triplets)")
            intent = None
        if intent:
            _phase = "3"
            try:
                data = None
                if intent["type"] == "classement":
                    data = await asyncio.wait_for(
                        cfg["get_classement"](intent["num_type"], intent["tri"], intent["limit"]),
                        timeout=_TIMEOUTS["stats_analysis"],
                    )
                    # EM: if user asks for both boules AND étoiles
                    _wants_both = cfg.get("wants_both_fn")
                    if data and _wants_both and intent["num_type"] == "boule" and _wants_both(message):
                        try:
                            star_data = await asyncio.wait_for(
                                cfg["get_classement"]("etoile", intent["tri"], intent["limit"]),
                                timeout=_TIMEOUTS["stats_analysis"],
                            )
                            if star_data:
                                star_intent = {**intent, "num_type": "etoile"}
                                enrichment_context = (
                                    cfg["format_complex_context"](intent, data)
                                    + "\n\n"
                                    + cfg["format_complex_context"](star_intent, star_data)
                                )
                                logger.info(f"{_lp} Requete complexe: classement boules + étoiles")
                                data = None
                        except Exception:
                            pass
                elif intent["type"] == "comparaison":
                    data = await asyncio.wait_for(
                        cfg["get_comparaison"](intent["num1"], intent["num2"], intent["num_type"]),
                        timeout=_TIMEOUTS["stats_analysis"],
                    )
                elif intent["type"] == "categorie":
                    data = await asyncio.wait_for(
                        cfg["get_categorie"](intent["categorie"], intent["num_type"]),
                        timeout=_TIMEOUTS["stats_analysis"],
                    )

                if data:
                    enrichment_context = cfg["format_complex_context"](intent, data)
                    logger.info(f"{_lp} Requete complexe: {intent['type']}")
            except Exception as e:
                logger.warning(f"{_lp} Erreur requete complexe: {e}")

    # Phase 3-bis : comparaison avec filtre temporel
    if not _continuation_mode and force_sql and not enrichment_context:
        intent = cfg["detect_requete_complexe"](message)
        if intent and intent["type"] == "comparaison":
            _phase = "3-bis"
            try:
                _date_from = cfg["extract_temporal_date"](message)
                data = await asyncio.wait_for(
                    cfg["get_comparaison_with_period"](
                        intent["num1"], intent["num2"], intent["num_type"], _date_from
                    ),
                    timeout=_TIMEOUTS["stats_analysis"],
                )
                if data:
                    enrichment_context = cfg["format_complex_context"](intent, data)
                    force_sql = False
                    logger.info(
                        f"{_lp} Phase 3-bis — comparaison temporelle "
                        f"{intent['num1']} vs {intent['num2']} (date_from={_date_from})"
                    )
            except Exception as e:
                logger.warning(f"{_lp} Erreur comparaison temporelle: {e}")

    # Phase P+ : co-occurrences N>3
    if not _continuation_mode and not enrichment_context:
        if not _detresse and cfg["detect_cooccurrence_high_n"](message):  # 1.6.083 (A bis-2)
            _phase = "P+"
            _high_n_resp = cfg["get_cooccurrence_high_n_response"](message, lang=lang)
            if _insult_prefix:
                _high_n_resp = _insult_prefix + "\n\n" + _high_n_resp
            logger.info(f"{_lp} Co-occurrence N>3 — redirection paires/triplets (lang={lang})")
            return _early(_high_n_resp, "hybride_cooccurrence")

    # Lot phase P — P-exact : combinaison précise demandée. HYBRIDE calcule
    # (paire de boules / d'étoiles, même chiffre que la page Statistiques) ou cède au SQL
    # encadré (triplet, boule + chance/étoile, période). Jamais de top 5 à la place d'un
    # chiffre demandé. Q4 : numéro hors plage → Phase OOR.
    # Demande de génération (Phase G) : les numéros cités sont des numéros imposés,
    # pas une combinaison à compter → ni P-exact ni Phase P générale à côté de la grille.
    _p_exact_sql = False
    _p_exact_handled = _phase_g_attempted
    _extract_combo = cfg.get("extract_combo_numbers")
    if not _continuation_mode and not enrichment_context and not _phase_g_attempted and _extract_combo and (
        cfg["detect_paires"](message) or cfg["detect_triplets"](message)
        or cfg["detect_combo_count"](message) or cfg["detect_combo_secondary"](message)
    ):
        _combo = _extract_combo(message)
        _main, _sec = _combo["main"], _combo["secondary"]
        if _combo["out_of_range"]:
            _p_exact_handled = True
            logger.info(f"{_lp} P-exact hors plage: main={_main} sec={_sec} → Phase OOR")
        elif len(_main) + len(_sec) >= 2:
            _p_exact_handled = True
            _phase = "P"
            _with_period = force_sql or cfg["has_temporal_filter"](message)
            _pair_fn = _pair_fmt = _pair_kw = None
            if len(_main) == 2 and not _sec:
                _pair_fn, _pair_fmt = cfg["get_single_pair"], cfg["format_single_pair_context"]
                _pair_kw = {"n1": _main[0], "n2": _main[1]}
            elif len(_sec) == 2 and not _main and cfg.get("get_single_star_pair"):
                _pair_fn, _pair_fmt = cfg["get_single_star_pair"], cfg["format_single_star_pair_context"]
                _pair_kw = {"s1": _sec[0], "s2": _sec[1]}
            if _pair_fn and not _with_period:
                _pair = None
                try:
                    _pair = await asyncio.wait_for(_pair_fn(**_pair_kw), timeout=_TIMEOUTS["stats_analysis"])
                except Exception as e:
                    logger.warning(f"{_lp} Erreur P-exact paire {_pair_kw}: {e}")
                if _pair:
                    enrichment_context = _pair_fmt(_pair)
                    logger.info(f"{_lp} P-exact paire injectee: {_pair_kw}")
                else:
                    enrichment_context = _COMBO_UNAVAILABLE_PAIR_GUARD + _COMBO_UNAVAILABLE_MESSAGES.get(
                        lang, _COMBO_UNAVAILABLE_MESSAGES["en"])
                    logger.warning(f"{_lp} P-exact paire indisponible: {_pair_kw}")
            else:
                # Q2/Q3/Q7 : triplet, boule + chance/étoile, paire sur période → SQL encadré
                # (force_sql saute OOR et Phase 1, run_text_to_sql s'exécute)
                _p_exact_sql = True
                force_sql = True
                logger.info(
                    f"{_lp} P-exact → SQL encadré: main={_main} sec={_sec} periode={_with_period}"
                )

    # Phase P : triplets
    if not _continuation_mode and not enrichment_context and not _p_exact_handled:
        if cfg["detect_triplets"](message):
            _phase = "P"
            try:
                triplets_data = await asyncio.wait_for(
                    cfg["get_triplet_correlations"](top_n=_P_TIES_FETCH), timeout=_TIMEOUTS["stats_analysis"]
                )
                if triplets_data:
                    # Lot 1.6.074 D3 : le formateur garde 5 lignes + ex aequo du 5e (plafond 10)
                    enrichment_context = cfg["format_triplets_context"](triplets_data)
                    if cfg["has_temporal_filter"](message):  # Lot phase P Q15
                        enrichment_context += _P_GENERAL_PERIOD_NOTE
                    logger.info(f"{_lp} Triplets injectes")
            except Exception as e:
                logger.warning(f"{_lp} Erreur triplets: {e}")

    # Phase P : paires
    if not _continuation_mode and not enrichment_context and not _p_exact_handled:
        if cfg["detect_paires"](message):
            _phase = "P"
            try:
                pairs_data = await asyncio.wait_for(
                    cfg["get_pair_correlations"](top_n=_P_TIES_FETCH), timeout=_TIMEOUTS["stats_analysis"]
                )
                if pairs_data:
                    # Lot 1.6.074 D3 : le formateur garde 5 lignes + ex aequo du 5e (plafond 10)
                    enrichment_context = cfg["format_pairs_context"](pairs_data)
                    # EM: star pairs
                    _get_star_pairs = cfg.get("get_star_pair_correlations")
                    if _get_star_pairs:
                        star_data = await asyncio.wait_for(
                            _get_star_pairs(top_n=_P_TIES_FETCH), timeout=_TIMEOUTS["stats_analysis"]
                        )
                        if star_data:
                            enrichment_context += "\n\n" + cfg["format_star_pairs_context"](star_data)
                    if cfg["has_temporal_filter"](message):  # Lot phase P Q15
                        enrichment_context += _P_GENERAL_PERIOD_NOTE
                    logger.info(f"{_lp} Paires injectees")
            except Exception as e:
                logger.warning(f"{_lp} Erreur paires: {e}")

    # ── Phase OOR : Détection numéro hors range ── (1.6.083 : neutralisée en détresse)
    if not _detresse and not _continuation_mode and not force_sql and not enrichment_context:
        _oor_num, _oor_type = cfg["detect_oor"](message)
        if _oor_num is not None:
            _phase = "OOR"
            _oor_streak = cfg["count_oor_streak"](history)
            _oor_resp = cfg["get_oor_response"](lang, _oor_num, _oor_type, _oor_streak)
            if _insult_prefix:
                _oor_resp = _insult_prefix + "\n\n" + _oor_resp
            logger.info(
                f"{_lp} Numero hors range: {_oor_num} "
                f"(type={_oor_type}, streak={_oor_streak})"
            )
            return _early(_oor_resp, "hybride_oor")

    # Lot phase P — grille avec numéros imposés (« une grille avec le 22 et le 10 ») :
    # le numéro cité est une contrainte de Phase G, pas une demande de stats. Ni Phase 1
    # ni text-to-SQL à côté de la grille : la grille porte seule la réponse.
    # Vraie multi-action (« les stats du 22 et une grille ») inchangée : sans « avec »,
    # aucun numéro imposé n'est extrait.
    _g_forced_only = False
    if _phase_g_attempted and not _continuation_mode and not force_sql and not enrichment_context:
        _num_g, _type_g = cfg["detect_numero"](message)
        if _num_g is not None:
            _forced_g = cfg["extract_forced_numbers"](message, game=cfg["game"])
            _sec_g = _forced_g.get(cfg["forced_secondary_key"])
            _sec_g = _sec_g if isinstance(_sec_g, list) else ([] if _sec_g is None else [_sec_g])
            _pool_g = _sec_g if _type_g in ("chance", "etoile") else _forced_g["forced_nums"]
            _g_forced_only = _num_g in _pool_g
            if _g_forced_only:
                logger.info(f"{_lp} Phase G numero impose {_type_g}={_num_g} → ni Phase 1 ni SQL")

    # Phase 1 : detection de numero simple
    if not _continuation_mode and not force_sql and not enrichment_context and not _g_forced_only:
        numero, type_num = cfg["detect_numero"](message)
        if numero is not None:
            _phase = "1"
            try:
                stats = await asyncio.wait_for(
                    cfg["get_numero_stats"](numero, type_num), timeout=_TIMEOUTS["stats_analysis"]
                )
                if stats:
                    enrichment_context = cfg["format_stats_context"](stats)
                    logger.info(f"{_lp} Stats BDD injectees: numero={numero}, type={type_num}")
                    # V99 F01: enrich with last draw numbers to prevent hallucination
                    _derniere = stats.get("derniere_sortie")
                    if _derniere:
                        _tirage_enriched = False
                        try:
                            _target = (
                                _date_cls.fromisoformat(_derniere)
                                if isinstance(_derniere, str) else _derniere
                            )
                            _tirage = await asyncio.wait_for(
                                cfg["get_tirage_data"](_target),
                                timeout=_TIMEOUTS["stats_analysis"],
                            )
                            if _tirage:
                                enrichment_context += "\n\n" + _format_last_draw_context(_tirage)
                                _tirage_enriched = True
                                logger.info(f"{_lp} Phase 1 enriched with last draw: {_target}")
                        except Exception as e:
                            logger.warning(f"{_lp} Phase 1 last draw enrichment error: {e}")
                        # V99 F04: guard when tirage numbers unavailable
                        if not _tirage_enriched:
                            _date_fr = _format_date_fr(str(_derniere))
                            enrichment_context += (
                                f"\n\n[AVERTISSEMENT : les numéros du tirage du {_date_fr} "
                                f"ne sont pas disponibles. NE PAS inventer de numéros.]"
                            )
            except Exception as e:
                logger.warning(f"{_lp} Erreur stats BDD (numero={numero}): {e}")

    # Phase SQL : Text-to-SQL fallback
    _sql_gen_kwargs_fn = cfg.get("sql_gen_kwargs")
    _sql_kw = {}
    if _sql_gen_kwargs_fn:
        _sql_kw["sql_gen_kwargs"] = _sql_gen_kwargs_fn(lang)
    _sql_failure_box = {}  # 1.6.078 (D6) — cause d'échec final de la génération SQL
    _sql_kw["failure_box"] = _sql_failure_box
    # Lot 1.6.082 bis (D-5) — contestation / relance sans chiffre ni demande de donnée : la génération
    # SQL est sautée, seulement quand elle aurait été tentée (force_sql jamais contourné).
    if (_contest_active and not force_sql and not _continuation_mode and not enrichment_context
            and not _g_forced_only and not _p_exact_sql and cfg["has_data_signal"](message)
            and not wants_data(_contest_message, _contest_lang)):
        _contest_sql_skipped = True
        logger.info(f"{_lp} Lot 1.6.082 bis : contestation sans demande de donnee, Phase SQL sautee")
    # Lot 1.6.083 (A bis-4, écart 8) — détresse : pas de Text-to-SQL, sauf demande de donnée (wants_data, langue
    # du module) ou force_sql ; même garde que le 082 bis (seulement quand le SQL aurait été tenté).
    if (_detresse and not _contest_sql_skipped and not force_sql and not _continuation_mode
            and not enrichment_context and not _g_forced_only and not _p_exact_sql
            and cfg["has_data_signal"](message) and not wants_data(_contest_message, _contest_lang)):
        _detresse_sql_skipped = True
        logger.info(f"{_lp} Lot 1.6.083 : detresse sans demande de donnee, Phase SQL sautee")
    if _g_forced_only or _contest_sql_skipped or _detresse_sql_skipped:
        _sql_query, _sql_status = None, "N/A"
    else:
        enrichment_context, _sql_query, _sql_status = await run_text_to_sql(
            message, http_client, gem_api_key, history,
            generate_sql_fn=cfg["generate_sql"], validate_sql_fn=cfg["validate_sql"],
            ensure_limit_fn=cfg["ensure_limit"], execute_sql_fn=cfg["execute_safe_sql"],
            format_result_fn=cfg["format_sql_result"], max_per_session=cfg["max_sql_per_session"],
            log_prefix=cfg["sql_log_prefix"], force_sql=force_sql,
            has_data_signal_fn=cfg["has_data_signal"],
            continuation_mode=_continuation_mode, enrichment_context=enrichment_context,
            lang=lang, **_sql_kw,
        )
    if (_sql_query or _sql_status != "N/A") and not _phase_g_error_label:
        _phase = "SQL"
    # Lot phase P — SQL encadré en échec (429, disjoncteur, timeout, NO_SQL, rejet,
    # erreur d'exécution, plafond de session LIMIT) : HYBRIDE le dit, il n'invente pas.
    # « Aucun résultat » réservé à EMPTY. LIMIT : garde + message de plafond (recharger la page).
    if _p_exact_sql and _sql_status not in ("OK", "EMPTY"):
        _combo_msgs = _SQL_LIMIT_MESSAGES if _sql_status == "LIMIT" else _COMBO_UNAVAILABLE_MESSAGES
        enrichment_context = _COMBO_UNAVAILABLE_SQL_GUARD + _combo_msgs.get(lang, _combo_msgs["en"])
        logger.warning(f"{_lp} P-exact SQL indisponible (status={_sql_status})")
    # Lot Gemini 1 G16 — grille générée : la garde « indisponible » (aucun chiffre) contredirait
    # la grille, qui porte alors seule la réponse
    # 1.6.085 (PC-4) — idem pour la garde « aucune donnée calculée » (NO_SQL / REJECTED)
    if _generation_context and enrichment_context.startswith((_SQL_UNAVAILABLE_GUARD, _SQL_NODATA_GUARD_PREFIX)):
        enrichment_context = ""
        logger.info(f"{_lp} SQL indisponible a cote d'une grille : garde retiree, la grille porte la reponse")
    # V141 A.3.1 BUG #4 — `_phase = "G"` préservé si Phase G failed (observability)

    if force_sql and (not enrichment_context or enrichment_context.startswith(_SQL_NODATA_GUARD_PREFIX)):
        logger.warning(
            f"{_lp} Phase SQL echouee avec filtre temporel, "
            f"PAS de fallback Phase 3 (evite stats all-time incorrectes) | "
            f'question="{message[:80]}"'
        )

    # ── Combine generation context + stats context ──
    if _generation_context and enrichment_context:
        enrichment_context = f"{enrichment_context}\n\n{_generation_context}"
        logger.info(f"{_lp} Multi-action: stats + generation combines")
    elif _generation_context:
        enrichment_context = _generation_context

    logger.info(
        f"{cfg['debug_prefix']} force_sql={force_sql} | continuation={_continuation_mode} | "
        f"enrichment={bool(enrichment_context)} | generation={bool(_generation_context)} | "
        f"question=\"{message[:60]}\" | history_len={len(history or [])}"
    )

    # V131.F — Log dédié fallthrough Gemini (catch-all : aucune phase n'a matché,
    # _phase resté à default "Gemini"). Permet monitoring (`gcloud logging read
    # '"[FALLTHROUGH_GEMINI]"'`) pour mesurer impact V131.H futur (guardrails
    # hors-scope LotoIA). Cf. audit READ-ONLY 2026-05-05 : 17.6% trafic + 11.3%
    # taux d'erreur sur cette catégorie.
    if _phase == "Gemini":
        logger.info(
            "[FALLTHROUGH_GEMINI] game=%s lang=%s history_len=%d question=%r",
            cfg.get("game", "loto"), lang, len(history or []), message[:80],
        )

    _session_ctx = cfg["build_session_context"](history, message)

    # Prepend country context (Phase GEO) if detected
    if _country_context:
        if enrichment_context:
            enrichment_context = _country_context + "\n\n" + enrichment_context
        else:
            enrichment_context = _country_context

    # ── Lot 1.6.082 bis (D-1, D-4, D-6) — bloc [CONTEXTE CONTESTATION] dans le message utilisateur
    # seulement (jamais dans enrichment_context : température, V131.G et contrôle 4 inchangés).
    # D-4 : aucune injection quand le tour mène à une génération de grille (Phase G atteinte).
    # Ligne de journal sans aucun texte du message.
    _contest_block = ""
    if _contest_active and not _phase_g_attempted:
        _contest_block = build_contest_block(cfg.get("game", "loto"), lang)
    if _contest_active:
        logger.info(
            "[CONTESTATION] game=%s lang=%s kind=%s phase=%s sql_skipped=%d",
            cfg.get("game", "loto"), lang, _contest, _phase, int(_contest_sql_skipped),
        )

    if _continuation_mode and _enriched_message:
        if _contest_block:
            user_text = f"[Page: {page}]\n\n{_contest_block}\n\n{_enriched_message}"
        else:
            user_text = f"[Page: {page}]\n\n{_enriched_message}"
    elif enrichment_context:
        _cb = f"{_contest_block}\n\n" if _contest_block else ""
        user_text = f"[Page: {page}]\n\n{enrichment_context}\n\n{_cb}[Question utilisateur] {message}"
    elif _contest_block:
        user_text = f"[Page: {page}]\n\n{_contest_block}\n\n[Question utilisateur] {message}"
    else:
        user_text = f"[Page: {page}] {message}"

    if _session_ctx:
        user_text = f"{_session_ctx}\n\n{user_text}"

    contents.append({"role": "user", "parts": [{"text": user_text}]})

    return None, {
        "system_prompt": system_prompt,
        "gem_api_key": gem_api_key,
        "contents": contents,
        "mode": mode,
        "insult_prefix": _insult_prefix,
        "history": history,
        "lang": lang,
        "fallback": _fallback,
        # V126 3.5-A: game-specific tirage lookup for Phase 0 post-hoc check
        "_get_tirage_fn": cfg["get_tirage_data"],
        # V126.1 F3: game identifier for EM stars check in _recheck_phase0_draw_accuracy
        "_game": cfg.get("game", "loto"),
        # V131.G — flag strict mode lu depuis env var au module-load (config/engine.py)
        "_strict_hallucination_block": STRICT_HALLUCINATION_BLOCK_ENABLED,
        # Lot 1.6.065 — contrôle 4 : flag, nombre de tirages, grilles des tours de génération
        "_strict_stat_check": STRICT_STAT_CHECK_ENABLED,
        "_draw_count": draw_count,
        "_engine_turn_grids": _engine_turn_grids(history, cfg),
        # Lot Gemini 1 G5 — grille du moteur en clair, utilisée par tous les replis du chat
        "_grid_fallback": _grid_fallback,
        "_chat_meta": {
            "phase": _phase, "t0": _t0, "lang": lang,
            "traffic_source": traffic_source,  # 1.6.077 — étiquette seule, jamais l'IP
            "sql_query": _sql_query, "sql_status": _sql_status,
            "sql_error_cause": _sql_failure_box.get("cause"),  # 1.6.078 (D6) / 1.6.079 (D11) — Sql* ou None
            "grid_count": _grid_count, "has_exclusions": _has_exclusions,
            "enrichment_context": enrichment_context,
            # Lot 1.6.082 bis (D-6) — non persistés (log_from_meta ne lit pas ces clés)
            "contestation": _contest, "contest_injected": bool(_contest_block),
            "contest_sql_skipped": _contest_sql_skipped,
            # Lot 1.6.083 — non persisté : ligne d'aide (D083-7 (b)) et filtre d'empathie (D083-11)
            "detresse": _detresse,
            "detresse_sql_skipped": _detresse_sql_skipped,  # A bis-4 — non persisté
        },
    }
