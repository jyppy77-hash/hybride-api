"""
Gemini interaction helpers for chat pipelines — F15 V83.

Extracted from chat_pipeline_shared.py to reduce cognitive complexity.
Contains: SSE formatting, chat logging, Gemini contents building,
non-streaming and streaming Gemini calls, pitch pipeline, JSON parsing.

Direction: chat_pipeline_shared.py imports FROM this module (not the reverse).

V131.A — Migration AI Studio httpx → Google Gen AI SDK (vertex AI target).
"""

import re
import json
import random
import asyncio
import logging
import time
from datetime import date

import httpx  # V131.A: conservé pour signature rétrocompat (ctx["_http_client"] typé)

from google.genai import errors as genai_errors, types

from services.circuit_breaker import gemini_breaker, CircuitOpenError
from services.gemini import stream_gemini_chat, _GEMINI_CHAT_TEMPERATURE, _as_int
from services.gemini_shared import (
    _get_client,
    _is_rate_limit_error,
    _track_error,  # 1.6.067 — traçage gemini_tracking des appels non tracés
    _track_usage,
    _VERTEX_MODEL_NAME,
    _V131_E_SAFETY_SETTINGS_RELAX,
)
from services.gemini_cache import pitch_cache
from services.chat_utils import (
    _clean_response, _strip_non_latin, _get_sponsor_if_due,
    _strip_sponsor_from_text, StreamBuffer,
)
from services.base_chat_utils import _CODE_FALLBACK, _format_last_draw_context, _has_tag_leak
from services.chat_logger import log_chat_exchange
from services.chat_stat_check import check_number_stats  # Lot 1.6.065 — contrôle 4
from services.chat_contestation import (  # Lot 1.6.083 — détresse, aide, empathie d'ouverture
    detect_detresse_any, empathy_opening, help_line, help_present,
)
from services.base_chat_detect_guardrails import is_priority_contest  # Lot 1.6.083 (A bis-3)

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════
# Lot 1.6.083 — ligne d'aide (D083-7 (b)) et empathie d'ouverture (D083-11 / D083-12)
# ═══════════════════════════════════════════════════════

# DETTE (12/12/2026, écart 5 de la phase A, lot ultérieur) : aucune ligne d'aide sur les chemins d'erreur —
# repli (fallback), aucun morceau reçu (NoChunks), flux tronqué, disjoncteur ouvert, 429 épuisé. Seules la
# réponse complète du modèle (flux, non-flux) et le remplacement du mode strict reçoivent l'aide.
def _aide_detresse(ctx: dict, response: str, lang: str) -> str:
    """D083-7 (b) — ligne d'aide à ajouter après la réponse du modèle ('' hors détresse ou si l'aide y est
    déjà : numéro ou site). Une ligne de journal [DETRESSE] par réponse, sans texte du message."""
    meta = ctx.get("_chat_meta") or {}
    if not meta.get("detresse"):
        return ""
    game = ctx.get("_game", "loto")
    lg = meta.get("lang", lang)
    dup = help_present(response, game, lg)
    logger.info("[DETRESSE] game=%s lang=%s route=%s aide_ajoutee=%d dedup=%d",
                game, lg, meta.get("phase"), int(not dup), int(dup))
    return "" if dup else help_line(game, lg)


def _empathy_active(ctx: dict) -> bool:
    """D083-11 — filtre actif seulement si le bloc de contestation a été injecté, jamais en détresse."""
    meta = ctx.get("_chat_meta") or {}
    return bool(meta.get("contest_injected")) and not meta.get("detresse")


def _apply_empathy(ctx: dict, text: str, lang: str) -> str:
    """D083-11 — même fonction en flux (texte final journalisé) et en non-flux ; journal sans texte."""
    if not _empathy_active(ctx):
        return text
    out, matched, removed = empathy_opening(text, final=True)
    if matched:
        meta = ctx.get("_chat_meta") or {}
        logger.info("[EMPATHIE_OUVERTURE] lang=%s retire=%d", meta.get("lang", lang), int(removed))
    return out

_MAX_HISTORY_MESSAGES = 20
# V131.F — Truncation agressive en mode continuation Phase 0 / AFFIRMATION.
# Réponses courtes ("oui", "ok") n'ont besoin que des derniers tours pour le
# contexte. 8 msgs = 4 user + 4 assistant ≈ 2 tours complets. Réduit la
# latence (~30-40% tokens input) sur cas pathologiques observés (32s "Oui je
# veux bien" sur CSV 30j) sans toucher anti-reintro / sponsor rotation
# (qui restent sur history complet, traités hors `build_gemini_contents`).
_MAX_HISTORY_MESSAGES_CONTINUATION = 8

# Timeout constants are defined in chat_pipeline_shared.py and passed as parameters.

# V99 F05 + V141 A.1: Factual data tags — when present, lower temperature to reduce hallucination
# V141 A.1 (HR6 confirmée empiriquement par audit V140 Phase 2.5 § BONUS 2) :
# extension de 3 → 15 tags. Phases 2/3/3-bis/P/EVAL/0-bis/G tournaient à T=0.6
# sur du contexte chiffré factuel. Substring match (any(tag in enrichment ...)).
_FACTUAL_TAGS = (
    # V99 originaux — Phase 1 / T / SQL
    "[RÉSULTAT SQL",
    "[RÉSULTAT TIRAGE",
    "[DONNÉES TEMPS RÉEL",
    # V141 A.1 — Phase 2 + EVAL (analyse grille)
    "[ANALYSE DE GRILLE",
    "[ÉVALUATION GRILLE UTILISATEUR",
    # V141 A.1 — Phase 3 (classement / comparaison / catégorie)
    "[CLASSEMENT",
    "[COMPARAISON",
    "[NUMÉROS",
    # V141 A.1 — Phase 3-bis (comparaison période)
    "[COMPARAISON SUR PÉRIODE",
    "[FRÉQUENCE SUR LA PÉRIODE",
    "[PROGRESSION",
    # V141 A.1 — Phase P (paires / triplets)
    "[CORRÉLATIONS DE PAIRES",
    "[CORRÉLATIONS DE TRIPLETS",
    # V141 A.1 — Phase 0-bis (prochain tirage)
    "[PROCHAIN TIRAGE",
    # V141 A.1 — Phase G (génération HYBRIDE)
    "[GRILLE GÉNÉRÉE PAR HYBRIDE",
    # Lot 1.6.065 — stats par numéro d'une grille (Phase 2, EVAL, EVAL_H)
    "[STATS PAR NUMÉRO",
)
_TEMPERATURE_FACTUAL = 0.2
_TEMPERATURE_CONVERSATIONAL = _GEMINI_CHAT_TEMPERATURE  # 0.6
# V126 3/5 : température intermédiaire pour Phase 0 dont l'historique récent
# contient un keyword SQL-évocateur (ex: "historique complet ?"). Réduit la
# créativité hallucinante sur "oui" qui suit une proposition data-oriented.
_TEMPERATURE_PHASE0_SQL_EVOCATIVE = 0.4


def _history_has_sql_evocative_tail(history: list | None, lang: str) -> bool:
    """V126 3/5 : dernier message assistant contient-il un keyword SQL-évocateur ?

    Réutilise `_is_sql_continuation` V125 comme source unique de vérité.
    Retourne False sur history vide / aucun assistant / keyword absent.
    """
    if not history:
        return False
    from services.base_chat_detect_intent import _is_sql_continuation
    for msg in reversed(history):
        role = getattr(msg, "role", None)
        content = getattr(msg, "content", None)
        if role is None and isinstance(msg, dict):
            role = msg.get("role")
            content = msg.get("content")
        if role == "assistant" and content:
            return _is_sql_continuation(content, lang)
    return False


def _get_temperature(ctx: dict) -> float:
    """Adaptive temperature.

    - V99 F05 : T=0.2 si contexte factuel (tag [RÉSULTAT SQL/TIRAGE/DONNÉES]).
    - V126 3/5 : T=0.4 si Phase 0 ET dernier assistant contient un keyword
      SQL-évocateur (historique / détail / liste complète…). Évite la
      génération créative d'un tirage inventé sur un "oui" enchaîné.
    - Sinon : T=0.6 conversationnel.
    """
    meta = ctx.get("_chat_meta") or {}
    enrichment = meta.get("enrichment_context", "")
    if any(tag in enrichment for tag in _FACTUAL_TAGS):
        return _TEMPERATURE_FACTUAL

    # V126 3/5 : Phase 0 + historique SQL-évocateur → T=0.4
    phase = meta.get("phase", "")
    if phase == "0":
        lang = meta.get("lang", "fr")
        if _history_has_sql_evocative_tail(ctx.get("history"), lang):
            return _TEMPERATURE_PHASE0_SQL_EVOCATIVE

    return _TEMPERATURE_CONVERSATIONAL

# V96+V99: Anti-hallucination — extract numbers from context and verify Gemini response
# V99 F03: broadened to match [RÉSULTAT TIRAGE] and [DONNÉES TEMPS RÉEL] in addition to [RÉSULTAT SQL]
# V141 A.4 PATCH V131.G Fix 2 : symétrie complète avec `_FACTUAL_TAGS` (15 tags V141 A.1).
# Avant ce patch, seuls 3 tags V99 étaient reconnus ici — asymétrie qui causait du
# bruit log `HALLUCINATION_ORPHAN_SEQUENCE` / `HALLUCINATION_ORPHAN_STAT_SINGLE`
# en Phase 2/3/3-bis/P/EVAL/0-bis/G (cas ID 2762 audit 11/05 où `[ANALYSE DE GRILLE]`
# n'était pas reconnu comme contexte factuel). Pattern construit dynamiquement
# depuis `_FACTUAL_TAGS` pour garantir la symétrie de manière permanente (toute
# évolution future de `_FACTUAL_TAGS` se reflète automatiquement ici).
_DATA_TAG_ALTERNATION = "|".join(re.escape(tag.lstrip("[")) for tag in _FACTUAL_TAGS)
_DATA_TAG_RE = re.compile(
    rf'\[(?:{_DATA_TAG_ALTERNATION})[^\]]*\](.*?)(?:\[/(?:RÉSULTAT SQL|RÉSULTAT TIRAGE)\]|$)',
    re.DOTALL,
)

# V99 F08: detect draw-like number sequences in Gemini response (e.g. "12 - 14 - 22 - 31 - 44")
# V100 R04: extended to support multilang conjunctions (et/and/y/und/en/e)
_DRAW_SEP = r'(?:\s*[-–—,]\s*|\s+(?:et|and|y|und|en|e)\s+)'
_DRAW_SEQUENCE_RE = re.compile(
    rf'(\d{{1,2}}){_DRAW_SEP}(\d{{1,2}}){_DRAW_SEP}(\d{{1,2}}){_DRAW_SEP}(\d{{1,2}}){_DRAW_SEP}(\d{{1,2}})',
)

# V141 A.3 — BUG #7 : Orphan stat-single detection (e.g. "Le 42, 95 fois",
# "42 - 95 apparitions", "Number 42 appeared 95 times"). Multilang keywords FR/EN/ES/PT/DE/NL.
# Détecte 1 numéro + 1 count + keyword "apparitions/times/etc." sans tag factuel.
_ORPHAN_STAT_KEYWORD = (
    r'(?:'
    r'fois|apparitions?|sorties?|tirages?|'    # FR
    r'times|appearances|draws|occurrences|'    # EN
    r'veces|apariciones|sorteos|'              # ES
    r'vezes|aparições|sorteios|'               # PT
    r'mal|erscheinungen|ziehungen|'            # DE
    r'keer|verschijningen|trekkingen'          # NL
    r')'
)
_ORPHAN_STAT_RE = re.compile(
    rf'\b(\d{{1,2}})\b[^\d\n]{{1,30}}\b(\d{{1,3}})\b[^\d\n]{{0,15}}{_ORPHAN_STAT_KEYWORD}\b',
    re.IGNORECASE,
)
# Lot 1.6.065 (annexe) — forme « mot-clé puis compte » : « Numéro 2 : Fréquence observée 125 »
# (cas 9405, non reconnue par _ORPHAN_STAT_RE). Journal seul, comme _ORPHAN_STAT_RE.
_ORPHAN_STAT_FREQ_FIRST_RE = re.compile(
    r'\b(\d{1,2})\b[^\d\n]{1,30}?'
    r'(?:fr[ée]quence|frequency|frecuencia|frequ[êe]ncia|h[äa]ufigkeit|frequentie)'
    r'(?:\s+(?:observ[ée]e|totale|observed|total|observada|gesamt|totaal))?'
    r'\s*(?:de\s+|of\s+|:)?\s*(\d{1,3})\b(?!\s*%)',
    re.IGNORECASE,
)


_STRICT_HALLUCINATION_MESSAGES = {
    "fr": "Voici les données exactes issues de notre base :\n\n{data}",
    "en": "Here are the exact data from our database:\n\n{data}",
    "es": "Aquí están los datos exactos de nuestra base de datos:\n\n{data}",
    "pt": "Aqui estão os dados exatos da nossa base de dados:\n\n{data}",
    "de": "Hier sind die genauen Daten aus unserer Datenbank:\n\n{data}",
    "nl": "Hier zijn de exacte gegevens uit onze database:\n\n{data}",
}


def _extract_last_factual_context(history: list | None) -> str | None:
    """V125 A2: récupère le dernier message assistant SI contient un tag factuel.

    Utilisé pour activer un check transitif hallucination sur Phase 0 (continuation)
    quand l'historique récent contient encore [RÉSULTAT TIRAGE], [RÉSULTAT SQL]
    ou [DONNÉES TEMPS RÉEL]. Retourne None si aucun tag factuel.
    """
    if not history:
        return None
    for msg in reversed(history):
        role = getattr(msg, "role", None)
        content = getattr(msg, "content", None)
        if role is None and isinstance(msg, dict):
            role = msg.get("role")
            content = msg.get("content")
        if role == "assistant" and content:
            if _DATA_TAG_RE.search(content):
                return content
            return None
    return None


def _check_sql_number_hallucination(
    enrichment_context: str, gemini_response: str, phase: str, log_prefix: str,
    lang: str = "fr", history: list | None = None, user_message: str = "",
) -> str | None:
    """Check Gemini response for hallucinated draw numbers.

    Returns None when the response is OK, or a safe replacement message
    when invented numbers are detected (V101 strict mode).

    V99 F03: HALLUCINATION_RISK (missing numbers) → log-only, returns None.
    V99 F08: HALLUCINATION_INVENTED (invented numbers) → log + returns safe
    replacement message containing the real data from enrichment context.
    V125 A2: scope Phase 0 transitif — check activé si l'historique récent
    contient un tag factuel (défense contre fuite résiduelle via history).
    V125 A3: détection orpheline inconditionnelle — log warning si séquence
    5-nums draw-like apparaît dans réponse sans aucun contexte factuel.
    V141 A.3: BUG #7 — orphan stat-single detection (1 num + N apparitions
    keywords FR/EN/ES/PT/DE/NL) sans tag factuel → log warning, log-only.
    """
    # V125 A3: orphan sequence detection (inconditional, log-only, any phase)
    if gemini_response:
        _seq_orphan = _DRAW_SEQUENCE_RE.search(gemini_response)
        if _seq_orphan and not _DATA_TAG_RE.search(enrichment_context or ""):
            logger.warning(
                "HALLUCINATION_ORPHAN_SEQUENCE: %s sequence '%s' in response "
                "but NO factual context tag. Phase=%s | excerpt=%.200s",
                log_prefix, _seq_orphan.group(0), phase, gemini_response[:200],
            )

    # V141 A.3 — BUG #7 : orphan stat-single (1 num + N apparitions) sans contexte factuel
    if gemini_response:
        _stat_orphan = (_ORPHAN_STAT_RE.search(gemini_response)
                        or _ORPHAN_STAT_FREQ_FIRST_RE.search(gemini_response))  # Lot 1.6.065
        if _stat_orphan and not _DATA_TAG_RE.search(enrichment_context or ""):
            try:
                _num_int = int(_stat_orphan.group(1))
            except (ValueError, TypeError):
                _num_int = 0
            # Anti faux positifs : numéro plausible (1-50, range max Loto+EM)
            if 1 <= _num_int <= 50:
                logger.warning(
                    "HALLUCINATION_ORPHAN_STAT_SINGLE: %s stat '%s' in response "
                    "but NO factual context tag. Phase=%s | excerpt=%.200s",
                    log_prefix, _stat_orphan.group(0), phase, gemini_response[:200],
                )

    # V125 A2: Phase 0 transitif — active check si historique récent factuel
    # V141 A.3.2 BUG #6: étendu à "AFFIRMATION" — cas terrain #2 8/05 21:06
    # ("Oui" après assistant cite [RÉSULTAT TIRAGE] → leak chiffres bruts).
    # Phase AFFIRMATION = continuation conversationnelle équivalent Phase 0.
    if phase in ("0", "AFFIRMATION"):
        transitive = _extract_last_factual_context(history)
        if not transitive:
            return None
        enrichment_context = transitive
    elif phase not in ("1", "T", "SQL"):
        return None
    # Lot Gemini 1 G7 (a) : union de TOUS les blocs factuels (stats, tirage, SQL, grille
    # générée…), et plus seulement le 1er. Un bloc « aucun résultat » n'apporte aucun numéro.
    bodies = [
        m.group(1) for m in _DATA_TAG_RE.finditer(enrichment_context or "")
        if "aucun résultat" not in m.group(1).lower()
    ]
    if not bodies:
        return None
    data_body = bodies[0]
    context_numbers = set()
    for _body in bodies:
        context_numbers |= set(re.findall(r'\b(\d{1,2})\b', _body))
    if not context_numbers:
        return None
    # Lot Gemini 1 G7 (b) : les numéros cités par l'utilisateur ne sont pas inventés
    # (cas 8452 : grille de l'utilisateur recopiée dans la réponse)
    user_numbers = set(re.findall(r'\b(\d{1,2})\b', user_message or ""))
    response_numbers = set(re.findall(r'\b(\d{1,2})\b', gemini_response))
    # Check 1: numbers from context missing in response — log-only (incomplete ≠ false)
    missing = set(re.findall(r'\b(\d{1,2})\b', data_body)) - response_numbers
    if missing:
        logger.warning(
            "HALLUCINATION_RISK: %s context numbers %s missing from Gemini response. "
            "Phase=%s | data_excerpt=%.200s",
            log_prefix, sorted(missing, key=int), phase, data_body.strip(),
        )
    # V99 F08 + V101 strict: invented numbers in draw-like sequences → BLOCK
    sequences = list(_DRAW_SEQUENCE_RE.finditer(gemini_response))
    if sequences:
        seq_match = sequences[0]
        invented = set(seq_match.groups()) - context_numbers - user_numbers
        # Lot Gemini 1 G7 (c) : séquences suivantes comparées en journal seul (aucun blocage)
        for _extra in sequences[1:]:
            _extra_invented = set(_extra.groups()) - context_numbers - user_numbers
            if _extra_invented:
                logger.warning(
                    "HALLUCINATION_INVENTED_EXTRA: %s numbers %s in response draw sequence "
                    "but ABSENT from context (log-only). Phase=%s | sequence=%s",
                    log_prefix, sorted(_extra_invented, key=int), phase, _extra.group(0),
                )
        if invented:
            logger.warning(
                "HALLUCINATION_INVENTED: %s numbers %s in response draw sequence "
                "but ABSENT from context. Phase=%s | sequence=%s",
                log_prefix, sorted(invented, key=int), phase,
                seq_match.group(0),
            )
            # V101: strict mode — return safe replacement with real data
            tpl = _STRICT_HALLUCINATION_MESSAGES.get(lang, _STRICT_HALLUCINATION_MESSAGES["fr"])
            return tpl.format(data=data_body.strip())
    return None
# This module does NOT import from shared (avoids circular dependency).


# ═══════════════════════════════════════════════════════
# V126 4/5 — DB schema whitelist + hallucinated identifier guard (option 4-Y)
# ═══════════════════════════════════════════════════════

# A2 — Fallback cache statique (colonnes réelles lues dans code V124 +
# migrations/add_indexes.sql + services/chat_sql.py + chat_sql_em.py).
# Utilisé si `_build_schema_whitelist` ne peut pas DESCRIBE la DB au boot
# (DB down, rolling upgrade…). Le service démarre quand même, logger.error
# signale l'usage du fallback. Test CI `test_fallback_matches_current_schema`
# compare cette liste à la vraie DB pour détecter un drift silencieux.
_SCHEMA_WHITELIST_FALLBACK: frozenset[str] = frozenset({
    # Loto `tirages`
    "id", "date_de_tirage", "jour_de_tirage",
    "boule_1", "boule_2", "boule_3", "boule_4", "boule_5",
    "numero_chance",
    "nombre_de_gagnant_au_rang1", "rapport_du_rang1",
    "created_at",
    # EM `tirages_euromillions`
    "etoile_1", "etoile_2",
})

# Whitelist globale populée au boot via DESCRIBE. Vide jusqu'à _build_schema_whitelist.
_SCHEMA_WHITELIST: set[str] = set()

# A1 — Regex resserrée : UNIQUEMENT pattern `lettres_chiffres` pur d'ID SQL.
# La variante `[a-z]+_[a-z]+` a été retirée car elle match du français naturel
# avec underscore (ex: `base_de_donnees`). Le pattern conservé (`boule_N`,
# `num_5`, etc.) est discriminant.
_SUSPICIOUS_IDENT_RE = re.compile(r'\b[a-z]{3,}_\d{1,2}\b')

# A1 — Liste noire explicite : hallucinations récurrentes NON-captées par la
# regex (car pas de chiffre suffixé). CC Max peut l'étendre selon patterns réels.
_KNOWN_HALLUCINATED_IDENTIFIERS: frozenset[str] = frozenset({
    "num_chance",       # vrai : numero_chance
    "date_tirage",      # vrai : date_de_tirage
    "draw_date",        # EN inventé
    "lucky_num",        # invention pure
    "ball_id",          # invention pure
    "star_id",          # EN inventé (vrai : etoile_1, etoile_2)
    "draw_id",          # EN inventé
    "number_chance",    # pseudo-anglais
    "chance_number",    # pseudo-anglais
})


async def _build_schema_whitelist() -> set[str]:
    """V126 4/5 (option Y) : construit la whitelist schéma DB au boot.

    DESCRIBE `tirages` + `tirages_euromillions` → populate `_SCHEMA_WHITELIST`.
    Fallback sur `_SCHEMA_WHITELIST_FALLBACK` si DB down (logger.error).

    Appelée depuis `main.py::lifespan` après init_pool_readonly.
    """
    global _SCHEMA_WHITELIST
    columns: set[str] = set()
    try:
        import db_cloudsql
        async with db_cloudsql.get_connection_readonly() as conn:
            cursor = await conn.cursor()
            for table in ("tirages", "tirages_euromillions"):
                try:
                    await cursor.execute(f"DESCRIBE {table}")
                    rows = await cursor.fetchall()
                    for r in rows:
                        col = r.get("Field") if isinstance(r, dict) else (r[0] if r else None)
                        if col:
                            columns.add(col.lower())
                except Exception as _e:
                    logger.warning(
                        "V126 4/5 DESCRIBE %s failed: %s — continuing",
                        table, _e,
                    )
        if columns:
            _SCHEMA_WHITELIST = columns
            logger.info(
                "V126 4/5 schema whitelist built from DB: %d columns (%s)",
                len(columns), sorted(columns)[:10],
            )
            return columns
    except Exception as e:
        logger.error(
            "V126 4/5 DESCRIBE failed entirely, falling back to static list: %s",
            e,
        )
    _SCHEMA_WHITELIST = set(_SCHEMA_WHITELIST_FALLBACK)
    logger.info(
        "V126 4/5 schema whitelist using STATIC FALLBACK: %d columns",
        len(_SCHEMA_WHITELIST),
    )
    return _SCHEMA_WHITELIST


def _check_sql_schema_hallucination(
    response: str, log_prefix: str, lang: str = "fr",
) -> str | None:
    """V126 4/5 : détecte des identifiants DB-like hallucinés dans la réponse.

    Deux couches combinées :
      - regex `_SUSPICIOUS_IDENT_RE` (lettres_chiffres) → ex `num_1`, `ball_5`
      - liste noire `_KNOWN_HALLUCINATED_IDENTIFIERS` pour patterns sans chiffre

    Tokens flagged = suspects non présents dans `_SCHEMA_WHITELIST`.
    Retourne un message safe si ≥ 1 suspect, None sinon.

    Garde-fou : si `_SCHEMA_WHITELIST` vide (boot DESCRIBE pas encore exécuté,
    ex. en tests sans startup), retourne None — évite FP sur init incomplète.
    """
    if not response or not _SCHEMA_WHITELIST:
        return None
    response_lower = response.lower()
    suspects: list[str] = []
    # Regex scan
    for match in _SUSPICIOUS_IDENT_RE.finditer(response_lower):
        tok = match.group(0)
        if tok not in _SCHEMA_WHITELIST:
            suspects.append(tok)
    # Liste noire
    for known in _KNOWN_HALLUCINATED_IDENTIFIERS:
        if known not in _SCHEMA_WHITELIST and re.search(
            r'\b' + re.escape(known) + r'\b', response_lower,
        ):
            if known not in suspects:
                suspects.append(known)
    if not suspects:
        return None
    logger.warning(
        "%s V126 4/5 SCHEMA_HALLUCINATION_DETECTED: %s | excerpt=%.200s",
        log_prefix, suspects[:5], response[:200],
    )
    return _STRICT_HALLUCINATION_MESSAGES.get(
        lang, _STRICT_HALLUCINATION_MESSAGES["fr"],
    ).format(data="(détails techniques retirés — reformule ta question sans jargon SQL)")


# ═══════════════════════════════════════════════════════
# V126 3.5-A — Phase 0 draw-date post-hoc verification (option A stricte)
# ═══════════════════════════════════════════════════════

# Multi-lang month names → number map. Couvre FR/EN/ES/PT/DE/NL + abrévs EN.
# Construit via boucle pour lisibilité — résultat : dict statique.
_MONTH_NAME_TO_NUM: dict[str, int] = {}
for _names, _n in (
    # FR
    (("janvier",), 1), (("février", "fevrier"), 2), (("mars",), 3),
    (("avril",), 4), (("mai",), 5), (("juin",), 6), (("juillet",), 7),
    (("août", "aout"), 8), (("septembre",), 9), (("octobre",), 10),
    (("novembre",), 11), (("décembre", "decembre"), 12),
    # EN (short forms included for "Jan 28, 2026" style)
    # V141 A.2 — `(("may",), 5)` ajouté : bug latent depuis V126.1 (oublié dans
    # la liste EN, le mois 5 EN n'était pas indexé). Révélé par defense-in-depth
    # A6.2 (restriction _MONTH_EN_RE explicite). Sans ce fix, `May 1st 2026`
    # matchait _DATE_RE_MDY mais KeyError sur le dict → silent None.
    (("january", "jan"), 1), (("february", "feb"), 2), (("march", "mar"), 3),
    (("april", "apr"), 4), (("may",), 5), (("june", "jun"), 6),
    (("july", "jul"), 7), (("august", "aug"), 8),
    (("september", "sep", "sept"), 9),
    (("october", "oct"), 10), (("november", "nov"), 11),
    (("december", "dec"), 12),
    # ES (duplicates with FR/EN ignored by dict update)
    (("enero",), 1), (("febrero",), 2), (("marzo",), 3),
    (("mayo",), 5), (("agosto",), 8), (("septiembre", "setiembre"), 9),
    (("octubre",), 10), (("noviembre",), 11), (("diciembre",), 12),
    # PT
    (("janeiro",), 1), (("fevereiro",), 2), (("março", "marco"), 3),
    (("maio",), 5), (("junho",), 6), (("julho",), 7),
    (("setembro",), 9), (("outubro",), 10), (("dezembro",), 12),
    # DE
    (("januar",), 1), (("februar",), 2), (("märz", "maerz"), 3),
    (("oktober",), 10), (("dezember",), 12),
    # NL
    (("januari",), 1), (("februari",), 2), (("maart",), 3),
    (("mei",), 5), (("augustus",), 8),
):
    for _name in _names:
        _MONTH_NAME_TO_NUM.setdefault(_name, _n)

# Pattern union sorted longest-first to avoid partial matches (ex: "jan" before "january")
_MONTH_RE = "(?:" + "|".join(
    sorted(set(_MONTH_NAME_TO_NUM), key=len, reverse=True)
) + ")"

# V141 A.2 — Mirroir des constantes `base_chat_detect_temporal.py` pour parser
# Gemini réponse (BUG #5/#9 audit V140 Phase 2.5). Naming local pour autonomie.

# Liste mois EN strict pour _DATE_RE_MDY restriction (defense-in-depth A6.2).
_MONTH_EN_RE = (
    r"(january|february|march|april|may|june|july|"
    r"august|september|october|november|december)"
)

# Suffixes ordinaux numériques DMY (FR/ES/PT/NL/EN/DE) longest-first.
_ORDINAL_NUMERIC_DMY_RE = r"(?:ème|er|st|nd|rd|th|do|°|º|ª|e)?"

# Suffixes ordinaux EN strict pour _DATE_RE_MDY (`May 1st 2026`).
_ORDINAL_NUMERIC_EN_RE_GEMINI = r"(?:st|nd|rd|th)?"

# Mots ordinaux 1er en lettres 6 langs (cas X1bis "premier mai 2026").
_ORDINAL_WORD_RE_GEMINI = (
    r"\b(?:"
    r"premier|première|premiere|"     # FR
    r"first|"                          # EN
    r"primero|primer|"                 # ES
    r"primeiro|primeira|"              # PT
    r"ersten|erste|erster|erstes|"     # DE
    r"eerste"                          # NL
    r")\b"
)

# Pattern D Month YYYY (FR/EN/DE/NL/PT/ES with optional "de") — the common form.
# V126.1 F1-bis : `\.?` ajouté après le jour pour accepter le format allemand
# `12. Dezember 2025` (point ordinal). Rétrocompat V126 `12 Dezember 2025` OK.
# V141 A.2 BUG #5 — `+ _ORDINAL_NUMERIC_DMY_RE` accepte `1er/1°/1ème/1st`.
# Capturing groups inchangés : group(1)=jour, group(2)=mois, group(3)=année.
_DATE_RE_DMY = re.compile(
    rf"\b(\d{{1,2}}){_ORDINAL_NUMERIC_DMY_RE}\.?\s*(?:de\s+)?"
    rf"({_MONTH_RE})\s+(?:de\s+)?(\d{{4}})\b",
    re.IGNORECASE,
)
# Pattern Month D, YYYY (EN US style)
# V141 A.2 BUG #5 + symétrie A6.2 — restriction `_MONTH_EN_RE` (defense-in-depth
# contre faux-positif multilang sur `mai 2026` capturant 20 de l'année).
# `+ _ORDINAL_NUMERIC_EN_RE_GEMINI` accepte `May 1st 2026`.
# Capturing groups inchangés : group(1)=mois (via _MONTH_EN_RE),
# group(2)=jour, group(3)=année.
_DATE_RE_MDY = re.compile(
    rf"\b{_MONTH_EN_RE}\s+(\d{{1,2}}){_ORDINAL_NUMERIC_EN_RE_GEMINI},?\s+(\d{{4}})\b",
    re.IGNORECASE,
)
# Pattern ISO YYYY-MM-DD — universal, tried first
_DATE_RE_ISO = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")

# V141 A.2 BUG #9 — DD/MM/YYYY numérique européen (cas X3 audit V140).
# Format français/UE majoritaire dans réponses Gemini (FR/ES/PT/DE/NL).
# Capturing groups : group(1)=jour, group(2)=mois, group(3)=année.
_DATE_RE_DMY_NUM = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")

# V141 A.2 BUG #5 — Ordinaux mots 6 langs (cas X1bis "premier mai 2026").
# Day=1 hardcoded en parsing (ces ordinaux signifient "1er").
# Capturing groups : group(1)=mois (via _MONTH_RE enrobant), group(2)=année.
_DATE_RE_DMY_WORD = re.compile(
    rf"{_ORDINAL_WORD_RE_GEMINI}\s+(?:de\s+|of\s+(?:the\s+)?)?"
    rf"({_MONTH_RE})\s+(?:de\s+|of\s+)?(\d{{4}})\b",
    re.IGNORECASE,
)

# V126.1 F3 — Extraction des 2 étoiles EM (6 langs + Unicode ★/☆/⭐).
# Formats observés prod / prompts Gemini :
#   FR : "étoiles 3 et 8", "étoile 3, étoile 8", "3 et 8 étoiles"
#   EN : "stars: 3 - 8", "stars 3 and 8", "star 3, star 8"
#   ES : "estrellas 3 y 8"     PT : "estrelas 3 e 8"
#   DE : "Sterne 3 und 8"      NL : "sterren 3 en 8"
# Le mot-clé étoile peut être répété entre les 2 chiffres ("star 3, star 8").
# Lot 1.6.074 CF-1 — un nombre n'est jamais coupé : (?<!\d) / (?!\d) autour de chaque groupe
# (« étoile 12 » était lu {1, 2} → faux PHASE0_DRAW_MISMATCH, prod 19/11 06:23 et 06:29 UTC).
# Lecture d'une paire : voir `_extract_cited_stars` (bornes 1-12, mot singulier encadré).
_STAR_WORDS = r'(?:[ée]toiles?|stars?|estrellas?|estrelas?|sterne?n?|sterren|[★☆⭐])'
_EM_STARS_RE = re.compile(
    _STAR_WORDS + r'\s*[:\-]?\s*(?<!\d)(\d{1,2})(?!\d)\s*[-–—,/]?\s*'
    r'(?:(?:et|and|y|e|und|en)\s+)?'
    + _STAR_WORDS + r'?\s*(?<!\d)(\d{1,2})(?!\d)',
    re.IGNORECASE,
)
# Lot 1.6.074 CF-1 — mot étoile au singulier (« l'étoile 12 », « star 12 », « Stern 12 ») : la
# suite « , 1 tirage » n'est pas une 2e étoile. Après un singulier, la paire exige un 2e mot
# étoile (« star 3, star 8 ») ou une conjonction (« étoile 3 et 8 »).
_STAR_WORD_SINGULAR_RE = re.compile(r'(?:[ée]toile|star|estrella|estrela|stern)$', re.IGNORECASE)
_STAR_PAIR_LINK_RE = re.compile(
    r'(?:\b(?:et|and|y|e|und|en)\b|' + _STAR_WORDS + r')', re.IGNORECASE)


def _extract_cited_stars(text: str) -> tuple[str, str] | None:
    """Lot 1.6.074 CF-1 — 1re paire d'étoiles citée dans `text` (nombres complets, 1 à 12).

    Une correspondance écartée (hors bornes, singulier sans lien) ne masque pas la suivante :
    la recherche reprend au caractère suivant son début.
    """
    pos = 0
    while True:
        m = _EM_STARS_RE.search(text or "", pos)
        if not m:
            return None
        s1, s2 = m.group(1), m.group(2)
        ok = 1 <= int(s1) <= 12 and 1 <= int(s2) <= 12
        if ok:
            word = text[m.start():m.start(1)].rstrip(" \t:-")
            if _STAR_WORD_SINGULAR_RE.search(word):
                ok = bool(_STAR_PAIR_LINK_RE.search(text[m.end(1):m.start(2)]))
        if ok:
            return s1, s2
        pos = m.start() + 1

# 1.6.056 P0-1 — Phase 2 : appariement date ↔ suite par ligne (cas chat_log 8011).
# En-tête du bloc d'analyse : `[ANALYSE DE GRILLE - 14 24 25 39 45 (chance: 3)]`
# (base_chat_utils._format_grille_context_base : boules triées, séparateur espace).
_GRID_HEADER_RE = re.compile(r'\[ANALYSE DE GRILLE - (\d{1,2}(?: \d{1,2}){4})\b')

# Lot Gemini 1 — grilles générées par HYBRIDE (`[GRILLE GÉNÉRÉE PAR HYBRIDE]` puis
# `Numéros : [4, 18, 27, 37, 44]`). Une grille générée n'est pas un tirage : le contrôle 2
# ne la compare jamais au tirage d'une date citée (multi-action stats + grille, staging 29/10).
_GEN_GRID_NUMS_RE = re.compile(r'\[GRILLE GÉNÉRÉE PAR HYBRIDE\]\s*\nNuméros : \[([\d,\s]+)\]')


def _generated_grids(enrichment_context: str) -> set[frozenset[int]]:
    """Boules (ensembles) des grilles générées présentes dans le contexte."""
    return {
        frozenset(int(n) for n in m.group(1).split(","))
        for m in _GEN_GRID_NUMS_RE.finditer(enrichment_context or "")
    }

# Mêmes motifs et même priorité que `_parse_draw_date_multilang` (inchangée pour les
# phases 0/1/T/3/3-bis), chaque motif avec sa conversion en `date`.
_DATE_PATTERNS_ORDERED = (
    (_DATE_RE_ISO, lambda m: date(int(m.group(1)), int(m.group(2)), int(m.group(3)))),
    (_DATE_RE_DMY_NUM, lambda m: date(int(m.group(3)), int(m.group(2)), int(m.group(1)))),
    (_DATE_RE_DMY, lambda m: date(
        int(m.group(3)), _MONTH_NAME_TO_NUM[m.group(2).lower()], int(m.group(1)))),
    (_DATE_RE_DMY_WORD, lambda m: date(int(m.group(2)), _MONTH_NAME_TO_NUM[m.group(1).lower()], 1)),
    (_DATE_RE_MDY, lambda m: date(
        int(m.group(3)), _MONTH_NAME_TO_NUM[m.group(1).lower()], int(m.group(2)))),
)


def _parse_draw_date_multilang(text: str) -> date | None:
    """V126 3.5-A + V141 A.2 : parse une date dans la réponse (6 langues + ISO).
    Retourne un objet `date` ou None si aucun pattern ne match.

    Ordre de tentative (V141 A.2 étendu) :
    - ISO `YYYY-MM-DD` (group 1=year, 2=month, 3=day)
    - DD/MM/YYYY numérique européen (V141 A.2 BUG #9 ; group 1=day, 2=month, 3=year)
    - D Month YYYY avec ordinal optionnel (V141 A.2 BUG #5 ; group 1=day, 2=month, 3=year)
    - Mots ordinaux 1er + Month YYYY (V141 A.2 BUG #5 cas X1bis ; group 1=month, 2=year, day=1)
    - Month D, YYYY EN strict avec ordinal optionnel (V141 A.2 symétrie A6.2 ; group 1=month, 2=day, 3=year)

    DMY_WORD précède MDY pour intercepter `first of May 2026` avant que MDY EN
    ne capture `(May, 20, ...)` faux-positif (équivalent BUG #1 dans le détecteur).

    Les erreurs ValueError (jour invalide) sont silencieuses → None.
    """
    m = _DATE_RE_ISO.search(text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    # V141 A.2 BUG #9 — DD/MM/YYYY numérique avant DMY pour précédence.
    m = _DATE_RE_DMY_NUM.search(text)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            pass
    m = _DATE_RE_DMY.search(text)
    if m:
        try:
            day = int(m.group(1))
            month = _MONTH_NAME_TO_NUM[m.group(2).lower()]
            year = int(m.group(3))
            return date(year, month, day)
        except (ValueError, KeyError):
            pass
    # V141 A.2 BUG #5 cas X1bis — mots ordinaux avant MDY pour intercepter
    # `first of May 2026` avant que MDY EN ne capture `(May, 20, ...)` faux-positif.
    m = _DATE_RE_DMY_WORD.search(text)
    if m:
        try:
            month = _MONTH_NAME_TO_NUM[m.group(1).lower()]
            year = int(m.group(2))
            return date(year, month, 1)  # Day=1 hardcoded
        except (ValueError, KeyError):
            pass
    m = _DATE_RE_MDY.search(text)
    if m:
        try:
            month = _MONTH_NAME_TO_NUM[m.group(1).lower()]
            day = int(m.group(2))
            year = int(m.group(3))
            return date(year, month, day)
        except (ValueError, KeyError):
            pass
    return None


def _find_draw_dates(text: str) -> list[tuple[int, int, date]]:
    """1.6.056 P0-1 : toutes les dates de tirage citées dans `text`, triées par position.

    Triplets (début, fin, date). Un motif de rang inférieur ne réutilise pas un passage
    déjà reconnu (« first of May 2026 » pris par DMY_WORD n'est pas relu par MDY).
    Dates invalides (31/02…) ignorées silencieusement.
    """
    found: list[tuple[int, int, date]] = []
    for regex, convert in _DATE_PATTERNS_ORDERED:
        for m in regex.finditer(text):
            if any(m.start() < end and start < m.end() for start, end, _ in found):
                continue
            try:
                found.append((m.start(), m.end(), convert(m)))
            except (ValueError, KeyError):
                pass
    return sorted(found)


def _pair_phase2_draw_citations(
    response: str, enrichment_context: str, log_prefix: str = "",
    generated: set[frozenset[int]] | frozenset = frozenset(),
) -> list[tuple[date, re.Match, str]]:
    """1.6.056 P0-1 : couples (date, suite citée, texte étoiles) à vérifier en Phase 2.

    Cas chat_log 8011 (29/29 blocages Phase 2 sur 30 j = faux positifs) : Gemini rappelle
    la grille soumise puis cite la date de « meilleure correspondance » du bloc
    `[ANALYSE DE GRILLE]` ; l'ancien croisement (1re suite × 1re date du texte entier)
    comparait la grille utilisateur au tirage de cette date.

    Règles :
      - une date n'est appariée qu'à une suite de SA ligne, la plus proche (à égalité,
        celle qui suit la date) ;
      - ligne titre « … date : » sans suite → 1re suite de la ligne non vide suivante,
        si celle-ci ne contient pas de date ;
      - la grille soumise (ensemble des 5 boules, ordre et séparateur indifférents) n'est
        écartée que pour une date présente dans le bloc d'analyse (meilleure
        correspondance / déjà sortie) : « ta grille est sortie le X » hors bloc reste vérifié ;
      - date sans suite, suite sans date : rien à vérifier.
    Étoiles EM : lues entre la fin de la suite retenue et la suite suivante de la ligne.

    Risque accepté (arbitrage Jyppy 19/10) : « ta grille est sortie le <date du bloc> »
    passe sans contrôle → log-only `PHASE2_GRID_PAIR_SKIPPED` pour le mesurer en prod.
    Couverture : toute date restée sans suite appariée (et non écartée comme grille) alors
    que la réponse contient une suite → log-only `PHASE2_DATE_UNPAIRED`, une fois par date.
    """
    header = _GRID_HEADER_RE.search(enrichment_context or "")
    grid: frozenset[int] | None = None
    block_dates: set[date] = set()
    if header:
        grid = frozenset(int(n) for n in header.group(1).split())
        block = enrichment_context[header.start():].split("\n\n", 1)[0]
        block_dates = {d for _, _, d in _find_draw_dates(block)}

    pairs: list[tuple[date, re.Match, str]] = []
    seen: set[tuple[date, frozenset[int]]] = set()
    handled: set[date] = set()           # dates appariées ou écartées comme grille soumise
    unpaired: dict[date, str] = {}       # date non appariée → 1re ligne où elle apparaît
    lines = response.splitlines()
    for i, line in enumerate(lines):
        dates = _find_draw_dates(line)
        if not dates:
            continue
        host, from_next_line = line, False
        seqs = list(_DRAW_SEQUENCE_RE.finditer(line))
        if not seqs:
            if not line.strip().rstrip("*_ ").endswith(":"):
                for _, _, d in dates:
                    unpaired.setdefault(d, line)
                continue
            nxt = next((j for j in range(i + 1, len(lines)) if lines[j].strip()), None)
            if nxt is None or _find_draw_dates(lines[nxt]):
                for _, _, d in dates:
                    unpaired.setdefault(d, line)
                continue
            host, from_next_line = lines[nxt], True
            seqs = list(_DRAW_SEQUENCE_RE.finditer(host))[:1]
        for d_start, d_end, cited_date in dates:
            candidates = []
            grid_skipped = False
            for s in seqs:
                if frozenset(int(n) for n in s.groups()) in generated:
                    continue  # Lot Gemini 1 — grille générée, pas un tirage
                if cited_date in block_dates and frozenset(int(n) for n in s.groups()) == grid:
                    logger.info(
                        "%s PHASE2_GRID_PAIR_SKIPPED: date=%s grid=%s | line=%.200s",
                        log_prefix, cited_date, sorted(grid),
                        " ".join(host.split()),
                    )
                    grid_skipped = True
                    continue
                candidates.append(s)
            if not candidates:
                if grid_skipped:
                    handled.add(cited_date)
                else:
                    unpaired.setdefault(cited_date, line)
                continue
            handled.add(cited_date)
            if from_next_line:
                seq = candidates[0]
            else:
                seq = min(candidates, key=lambda s, ds=d_start, de=d_end: (
                    max(ds - s.end(), s.start() - de, 0), s.start() < ds,
                ))
            key = (cited_date, frozenset(int(n) for n in seq.groups()))
            if key in seen:
                continue
            seen.add(key)
            next_start = next((s.start() for s in seqs if s.start() >= seq.end()), len(host))
            pairs.append((cited_date, seq, host[seq.end():next_start]))
    # 1.6.056 P0-1 — mesure de couverture (log-only, aucun effet sur les couples renvoyés).
    response_seqs = list(_DRAW_SEQUENCE_RE.finditer(response)) if unpaired else []
    if response_seqs:
        grid_in_response = grid is not None and any(
            frozenset(int(n) for n in s.groups()) == grid for s in response_seqs
        )
        for cited_date, date_line in unpaired.items():
            if cited_date in handled:
                continue
            logger.info(
                "%s PHASE2_DATE_UNPAIRED: date=%s in_block=%s grid_in_response=%s | line=%.200s",
                log_prefix, cited_date, cited_date in block_dates, grid_in_response,
                " ".join(date_line.split()),
            )
    return pairs


async def _verify_cited_draw(
    parsed_date: date, seq_match: re.Match, stars_text: str,
    lang: str, log_prefix: str, get_tirage_fn, game: str,
    stars_fallback_text: str = "",
) -> str | None:
    """Compare un tirage cité (date + 5 boules, + étoiles EM) au vrai tirage en base.

    1.6.056 P0-1 : corps extrait tel quel de `_recheck_phase0_draw_accuracy` (timeout 1s
    V127, logs et messages inchangés) pour servir aussi l'appariement Phase 2.
    `stars_text` : texte où chercher les étoiles EM (Lot 1.6.074 CF-1 : texte qui suit la
    suite retenue, hors Phase 2 comme en Phase 2). `stars_fallback_text` : repli si aucune
    paire n'y figure (réponse entière hors Phase 2 ; vide en Phase 2, comportement inchangé).
    """
    # V127 — timeout réduit 3s → 1s (audit V126.1 décision 4 Option C).
    # Garde le bloquant pour préserver la défense anti-hallucination V126,
    # mais limite l'impact latence non-streaming à +1s pire cas (vs +3s avant).
    # DB readonly p95 < 100ms en charge normale → 0 dégradation observable.
    try:
        tirage = await asyncio.wait_for(get_tirage_fn(parsed_date), timeout=1.0)
    except asyncio.TimeoutError:
        logger.warning(
            "%s V127 reapply TIMEOUT (1s) on DB lookup for %s — log-only fallback",
            log_prefix, parsed_date,
        )
        return None
    except Exception as e:
        logger.warning(
            "%s V126 3.5-A reapply DB lookup error for %s: %s",
            log_prefix, parsed_date, e,
        )
        return None
    if not tirage:
        logger.warning(
            "%s V126 3.5-A PHASE0_DATE_NOT_IN_DB: date=%s cited but absent | "
            "cited_seq=%s",
            log_prefix, parsed_date, seq_match.group(0),
        )
        return _STRICT_HALLUCINATION_MESSAGES.get(
            lang, _STRICT_HALLUCINATION_MESSAGES["fr"],
        ).format(data=f"(aucune donnée disponible pour le {parsed_date})")
    real_nums = set(str(n) for n in tirage["boules"])
    cited_nums = set(seq_match.groups())
    boules_mismatch = cited_nums != real_nums

    # V126.1 F3 : check étoiles EM (5 boules correctes mais étoiles fausses
    # possible → défense-en-profondeur).
    stars_mismatch = False
    cited_stars: set[str] = set()
    real_stars: set[str] = set()
    if game == "em" and tirage.get("etoiles"):
        # Lot 1.6.074 CF-1 — paire lue d'abord dans `stars_text` (texte qui suit la suite citée),
        # puis, à défaut, dans `stars_fallback_text` (réponse entière, hors Phase 2).
        stars_pair = _extract_cited_stars(stars_text)
        if stars_pair is None and stars_fallback_text:
            stars_pair = _extract_cited_stars(stars_fallback_text)
        if stars_pair:
            cited_stars = {str(int(s)) for s in stars_pair}
            real_stars = {str(s) for s in tirage["etoiles"]}
            if cited_stars != real_stars:
                stars_mismatch = True

    if boules_mismatch or stars_mismatch:
        logger.warning(
            "%s V126.1 PHASE0_DRAW_MISMATCH: date=%s boules_real=%s boules_cited=%s "
            "stars_mismatch=%s stars_real=%s stars_cited=%s",
            log_prefix, parsed_date,
            sorted(real_nums, key=int),
            sorted(cited_nums, key=int),
            stars_mismatch,
            sorted(real_stars, key=int) if real_stars else [],
            sorted(cited_stars, key=int) if cited_stars else [],
        )
        safe_data = _format_last_draw_context(tirage)
        return _STRICT_HALLUCINATION_MESSAGES.get(
            lang, _STRICT_HALLUCINATION_MESSAGES["fr"],
        ).format(data=safe_data)
    return None


async def _recheck_phase0_draw_accuracy(
    response: str, phase: str, lang: str, log_prefix: str,
    get_tirage_fn,
    game: str = "loto",
    *,
    enrichment_context: str = "",
) -> str | None:
    """V126 3.5-A + V126.1 F3 + V131.G : Post-hoc — si la réponse Gemini cite
    un tirage (date + séquence 5-numéros), vérifier que les numéros
    correspondent au vrai tirage en base.

    V126.1 F3 : si `game == "em"` et le tirage a des étoiles, extraire aussi
    les 2 étoiles citées dans la réponse via `_EM_STARS_RE` et les comparer
    au vrai tirage. Mismatch sur boules OU étoiles → replacement.

    V131.G — Phase coverage étendue de "0" → ("0", "1", "T") pour couvrir :
      - Phase 0 (continuation enrichie) : cas V126 historique
      - Phase 1 (single number stats) : cas terrain Jyppy 5/05/2026 12:04
        (question méta-historique mal routée Phase 1, hallucination grille
        HYBRIDE recyclée, V126 strict ne déclenchait pas)
      - Phase T (tirage temporel explicite) : recheck pertinent par design

    V141 A.3 — Phase coverage étendue à ("0", "1", "T", "2", "3", "3-bis") :
      - Phase 2 (analyse grille utilisateur soumise) : Gemini peut citer un
        tirage de comparaison statistiques → recheck pertinent
      - Phase 3 (requête complexe — classement / comparaison / catégorie) :
        peut citer tirages historiques → recheck pertinent
      - Phase 3-bis (comparaison sur période avec progression %) : peut citer
        tirages témoins → recheck pertinent

    V141 A.4 PATCH V131.G — 2 nouveaux guards défensifs sur `enrichment_context` :
      - Fix 1 : skip Check 2 si phase ∈ ("2", "3", "3-bis") ET aucun `_DATA_TAG_RE`
        n'est présent dans le contexte. Ces phases utilisent `[ANALYSE DE GRILLE]`
        / `[CLASSEMENT]` / `[COMPARAISON]` comme source primaire statistique
        (pas un tirage individuel). Quand Gemini cite un tirage DB de comparaison
        secondaire, `_DRAW_SEQUENCE_RE` capture mal la séquence cible (cas ID 2762
        11/05 : grille USER `1-18-20-28-32` capturée vs tirage DB de comparaison
        cité `1-12-28-31-32` du 18/06/2022) → faux positif structurel. Fix 2
        rend ces tags reconnus par `_DATA_TAG_RE` → Fix 1 active la garde sur
        absence du tag (signal "pas de contexte factuel exploitable").
      - Fix 3 : skip Check 2 si `[CONTEXTE TIRAGE À VENIR]` ou
        `[CONTEXTE PAS DE TIRAGE CE JOUR]` présent (tags Item 5 V141 A.3).
        Gemini peut hériter de la date future dans sa réponse + générer une
        grille HYBRIDE → parser capture la date → DB lookup → date pas en DB
        → faux positif `PHASE0_DATE_NOT_IN_DB`. Cas non reproduit dimanche
        10/05 mais structurellement à risque dès qu'un user demandera une
        grille pour une vraie date future.

    1.6.056 P0-1 — Phase 2 : appariement date ↔ suite par ligne et grille soumise
    écartée quand sa date vient du bloc `[ANALYSE DE GRILLE]` (cf.
    `_pair_phase2_draw_citations`). Fix 1 conservé (skip si aucun tag). Phases
    0/1/T/3/3-bis : croisement historique 1re suite × 1re date inchangé.

    Note rétrocompat : les préfixes log "PHASE0_DATE_NOT_IN_DB" et
    "PHASE0_DRAW_MISMATCH" sont conservés (non renommés) malgré l'extension
    phase coverage, pour préserver les commandes `gcloud logging read` et les
    tests V126 existants. Le champ `phase` dans le log ligne 552 indique la
    vraie phase déclenchante (0/1/T/2/3/3-bis).

    Args:
        response: texte Gemini post-clean
        phase: phase détectée — V131.G accepte ("0", "1", "T") sinon early return
        lang: code langue 6 langs (fr/en/es/pt/de/nl)
        log_prefix: préfixe pour warnings
        get_tirage_fn: async (date) -> dict|None game-specific
        game: "loto" (défaut rétrocompat V126) ou "em"
        enrichment_context: contexte enrichi injecté (V141 A.4 PATCH V131.G,
            kwarg-only, défaut "" pour rétrocompat appels existants). Utilisé
            par Fix 1 (skip Phase 2/3/3-bis sans `_DATA_TAG_RE`) et Fix 3
            (skip si tag `[CONTEXTE TIRAGE À VENIR]` / `[CONTEXTE PAS DE TIRAGE
            CE JOUR]` présent).

    Returns :
      - message safe (str) si mismatch détecté → utiliser côté non-stream
        pour remplacer la réponse. Sur stream : log-only (stream déjà émis).
      - None si phase hors ("0", "1", "T"), pas de séquence, pas de date, ou numéros OK.

    Budget DB : 1 appel `get_tirage_fn(date)` avec timeout 1s (V127). Échec DB
    (timeout/erreur) → warning + return None, ne bloque jamais.
    """
    # V131.G — extend phase coverage : Phase 1 + T en plus de Phase 0
    # (cas terrain Jyppy 5/05 : question méta-historique → Phase 1 → halluci grille HYBRIDE)
    # V141 A.3 — extend phase coverage : Phase 2 + 3 + 3-bis en plus de 0/1/T
    if phase not in ("0", "1", "T", "2", "3", "3-bis") or not response:
        return None

    # V141 A.4 PATCH V131.G Fix 1 — Skip Check 2 sur Phase 2/3/3-bis quand le
    # contexte enrichi ne contient AUCUN tag `_DATA_TAG_RE` (15 tags symétriques
    # V141 A.4 Fix 2). Sans contexte factuel exploitable, le parser
    # `_DRAW_SEQUENCE_RE` capture mal la séquence cible (cf cas ID 2762 11/05
    # grille USER vs tirage DB de comparaison) → faux positif structurel garanti.
    if phase in ("2", "3", "3-bis"):
        if not _DATA_TAG_RE.search(enrichment_context or ""):
            logger.info(
                "%s [V131.G PATCH] Skip Check 2 (phase=%s) — no _DATA_TAG_RE in context",
                log_prefix, phase,
            )
            return None

    # V141 A.4 PATCH V131.G Fix 3 — Skip Check 2 si le contexte signale un
    # tirage à venir ou un jour sans tirage (Item 5 V141 A.3). Gemini peut
    # hériter de la date future dans sa réponse + générer une grille HYBRIDE
    # → parser `_parse_draw_date_multilang` capture la date → DB lookup →
    # date absente (future) → faux positif `PHASE0_DATE_NOT_IN_DB`.
    if enrichment_context and (
        "[CONTEXTE TIRAGE À VENIR]" in enrichment_context
        or "[CONTEXTE PAS DE TIRAGE CE JOUR]" in enrichment_context
    ):
        logger.info(
            "%s [V131.G PATCH] Skip Check 2 (phase=%s) — future draw context tag present",
            log_prefix, phase,
        )
        return None

    if not get_tirage_fn:
        return None
    # Lot Gemini 1 — les grilles générées citées dans la réponse ne sont pas des tirages
    generated = _generated_grids(enrichment_context)
    # 1.6.056 P0-1 — Phase 2 : chaque date vérifiée contre la suite de sa ligne,
    # grille soumise écartée si la date vient du bloc d'analyse (cas 8011).
    if phase == "2":
        for parsed_date, seq_match, stars_text in _pair_phase2_draw_citations(
            response, enrichment_context, log_prefix, generated=generated,
        ):
            replacement = await _verify_cited_draw(
                parsed_date, seq_match, stars_text, lang, log_prefix, get_tirage_fn, game,
            )
            if replacement:
                return replacement
        return None
    # Lot Gemini 1 — 1re suite qui n'est pas une grille générée (au lieu de la 1re suite)
    sequences = list(_DRAW_SEQUENCE_RE.finditer(response))
    seq_match = next(
        (s for s in sequences if frozenset(int(n) for n in s.groups()) not in generated), None)
    if generated and sequences and seq_match is not sequences[0]:
        logger.info(
            "%s PHASE_GEN_GRID_SKIPPED: grille générée écartée du contrôle 2 | sequence=%s",
            log_prefix, sequences[0].group(0),
        )
    if not seq_match:
        return None
    parsed_date = _parse_draw_date_multilang(response)
    if not parsed_date:
        return None
    # Lot 1.6.074 CF-1 — étoiles lues après la suite citée (format « b1 - … - b5 | Étoiles : e1 - e2 »),
    # repli sur la réponse entière si aucune paire n'y figure.
    return await _verify_cited_draw(
        parsed_date, seq_match, response[seq_match.end():], lang, log_prefix, get_tirage_fn, game,
        stars_fallback_text=response,
    )


# ═══════════════════════════════════════════════════════
# SSE event formatter
# ═══════════════════════════════════════════════════════

def sse_event(data: dict) -> str:
    """Format dict as SSE event line: data: {...}\\n\\n"""
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


# ═══════════════════════════════════════════════════════
# Chat logger wrapper
# ═══════════════════════════════════════════════════════

def log_from_meta(meta, module, lang, message, response_preview="",
                  is_error=False, error_detail=None, tokens_in=0, tokens_out=0, tag_leak=False):
    """Call log_chat_exchange from _chat_meta dict.

    1.6.055 — tokens_in/out : tokens Gemini de la réponse finale (pas la génération SQL).
    1.6.078 (D6) — si la réponse finale n'est pas une erreur, error_detail hérite de meta["sql_error_cause"].
    1.6.079 (D3) — préséance quand plusieurs causes coexistent :
      1) cause de la réponse finale (flux `Stream*`, repli, `EchoedFallback`… : is_error=True) ;
      2) sinon meta["sql_error_cause"] (`SqlVertex429`, `SqlExecError`, `SqlGenError`,
         `SqlRoUnavailable`, `SqlTimeout`, `SqlError`) ;
      3) sinon `TagLeak` (tag_leak=True : balise SQL longue ou ligne interne dans le texte brut livré).
    """
    if not meta:
        return
    if not is_error:
        error_detail = error_detail or meta.get("sql_error_cause") or ("TagLeak" if tag_leak else None)
    log_chat_exchange(
        module=module, lang=meta.get("lang", lang), question=message,
        response_preview=response_preview,
        phase_detected=meta.get("phase", "unknown"),
        sql_generated=meta.get("sql_query"),
        sql_status=meta.get("sql_status", "N/A"),
        duration_ms=int((time.monotonic() - meta["t0"]) * 1000),
        grid_count=meta.get("grid_count", 0),
        has_exclusions=meta.get("has_exclusions", False),
        is_error=is_error, error_detail=error_detail,
        gemini_tokens_in=tokens_in, gemini_tokens_out=tokens_out,
        traffic_source=meta.get("traffic_source", "public"),  # 1.6.077
    )


# ═══════════════════════════════════════════════════════
# History processing — build Gemini contents array
# ═══════════════════════════════════════════════════════

# V131.G — Strip tags techniques HYBRIDE des messages assistant historiques.
# Cas terrain prod 5/05/2026 12:04 : Gemini a recyclé les chiffres
# `[GRILLE GÉNÉRÉE PAR HYBRIDE]\nNuméros : [1, 10, 12, 29, 49]\nÉtoiles : [2, 10]`
# d'un message assistant antérieur comme réponse à "10ème tirage de 2021"
# (hallucination context-leak certifiée — cf. audit V131.G Q9).
#
# 3 tags strippés (option A2 chirurgicale + préventive) :
#   [GRILLE GÉNÉRÉE PAR HYBRIDE]   — bloc Phase G generation context
#   [BREAKDOWN — Critères de sélection]  — détails statistiques grille
#   [CONTRAINTES UTILISATEUR]      — exclusions imposées Phase G
#
# Le strip s'arrête au double saut de ligne suivant (séparateur de bloc) ou EOF.
# Préserve le texte conversationnel naturel autour des tags.
# Regex non-greedy `.*?` avec re.DOTALL pour couvrir multi-ligne et bornage
# par lookahead `\n\n` (séparateur de bloc) ou `\Z` (EOF). Pattern `.*?` (vs
# `[^\[]*?`) car le contenu peut légitimement contenir des `[` internes
# (ex: `Numéros : [1, 10, 12, 29, 49]`).
_HYBRIDE_TAG_STRIP_RE = re.compile(
    r'\[(?:GRILLE GÉNÉRÉE PAR HYBRIDE|BREAKDOWN[^\]]*|CONTRAINTES UTILISATEUR)\].*?(?=\n\n|\Z)',
    re.DOTALL,
)


def _strip_hybride_tags(text: str) -> str:
    """V131.G — Strip tags techniques HYBRIDE des messages assistant.

    Préserve le texte conversationnel naturel. Symétrique à
    `_strip_sponsor_from_text` (déjà appliqué L633). Idempotent : retourne
    `text` inchangé si aucun tag présent.
    """
    if not text:
        return text
    return _HYBRIDE_TAG_STRIP_RE.sub("", text).strip()


# ─────────────────────────────────────────────────────────────────────
# V142.F-bis — Filtre déterministe anti-fuite du bloc d'ancrage temporel
# ─────────────────────────────────────────────────────────────────────
# Le bloc [CONTEXTE TEMPOREL …] injecté par _build_temporal_anchor() dans le
# system_prompt (chat_pipeline_shared.py) fuit par intermittence côté user
# malgré l'instruction "NE JAMAIS AFFICHER NI RECOPIER CE BLOC" — une
# instruction réduit le risque mais ne le supprime pas. Prod 26/05 (Loto FR) :
# "Date : 26 mai 2026 Jour : mardi---On est mardi 26 mai 2026 ! …". Ceinture +
# bretelles : l'instruction prompt reste (elle aide), ce filtre garantit le zéro
# fuite. Tout est ancré en TÊTE de réponse et borné à 1 ligne (anti sur-filtrage).

# (a) Balise interne exacte — strippée PARTOUT (comme les autres tags internes).
_TEMPORAL_ANCHOR_TAG_RE = re.compile(r'\[CONTEXTE TEMPOREL[^\]]*\]', re.IGNORECASE)
# (b) Ligne data du bloc exact, en TÊTE : "Date du jour réelle : …" (1 ligne).
_TEMPORAL_ANCHOR_EXACT_LINE_RE = re.compile(
    r'^\s*Date du jour réelle\s*:[^\n]*', re.IGNORECASE)
# (c) Phrase d'instruction du bloc exact, en TÊTE (1 ligne).
_TEMPORAL_ANCHOR_INSTRUCTION_RE = re.compile(
    r'^\s*Utilise EXCLUSIVEMENT cette date[^\n]*', re.IGNORECASE)
# (d) Reformulation "Date : <date> Jour : <jour>" en TÊTE. Le jour fuité est
#     TOUJOURS un nom de jour FR (le bloc émet _JOURS_FR quelle que soit la
#     langue) → borne de fin déterministe sur ce token unique, puis absorption
#     d'un éventuel séparateur "---". Couvre les 3 cas : "…mardi---texte",
#     "…mardi texte" (sans terminateur), "…mardi"<fin>. Fallback terminateur
#     "---"/"\n" si jour traduit/inconnu. Le couple "Date :" + "Jour :" + jour
#     FR est requis → une date dite naturellement n'est jamais touchée.
_FR_JOURS = r'lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche'
_TEMPORAL_ANCHOR_REFORMULATED_RE = re.compile(
    r'^\s*\[?\s*Date\s*:[^\n]*?Jour\s*:\s*'
    r'(?:(?:' + _FR_JOURS + r')\b\s*-*|[^\n]*?(?:-{2,}|\n))',
    re.IGNORECASE,
)
# (e) Lot 1.6.074 CF-7 — lignes « <étiquette> : <valeur> » en TÊTE (3 au plus), étiquette prise dans
#     une liste fermée de libellés date / jour / heure en 6 langues (fuites T4-NL « Datum / Jour »,
#     « Dag / Datum / Tijd », T7-PT « Date » puis « Jour » sur 2 lignes). Ligne entière, terminée par
#     un saut de ligne, valeur courte (≤ 40 caractères) : une date dite en phrase n'est jamais touchée.
_ANCHOR_LABELS = r'date|jour|day|time|fecha|d[ií]a|hora|data|dia|datum|tag|uhrzeit|dag|tijd'
_TEMPORAL_ANCHOR_LABEL_LINE_RE = re.compile(
    r'^[ \t]*\[?[ \t]*(?:' + _ANCHOR_LABELS + r')[ \t]*:[ \t]*[^\n!?]{1,40}?[ \t]*\]?[ \t]*\r?\n',
    re.IGNORECASE,
)
_ANCHOR_LABEL_LINES_MAX = 3


def _strip_temporal_anchor_leak(text: str) -> str:
    """V142.F-bis — retire toute fuite du bloc d'ancrage temporel en TÊTE de réponse.

    Filtre DÉTERMINISTE (ceinture + bretelles vs l'instruction prompt). Retire QUE :
      - la balise interne [CONTEXTE TEMPOREL …] (partout) ;
      - en TÊTE : la ligne "Date du jour réelle : …", la phrase "Utilise
        EXCLUSIVEMENT cette date …", et la reformulation "Date : <date>
        Jour : <jour FR>[---]" ;
      - en TÊTE (Lot 1.6.074 CF-7) : jusqu'à 3 lignes « <étiquette> : <valeur> » dont
        l'étiquette est un libellé date / jour / heure des 6 langues (Datum, Dag, Tijd, Fecha…).
    NE touche PAS une date dite naturellement ("On est mardi 26 mai 2026 !").
    Jamais d'exception ; si rien ne matche, retourne `text` inchangé (byte-identique,
    le lstrip n'est appliqué que si un strip a effectivement eu lieu).
    """
    if not text:
        return text
    try:
        out = _TEMPORAL_ANCHOR_TAG_RE.sub('', text)
        out = _TEMPORAL_ANCHOR_EXACT_LINE_RE.sub('', out, count=1)
        out = _TEMPORAL_ANCHOR_INSTRUCTION_RE.sub('', out, count=1)
        out = _TEMPORAL_ANCHOR_REFORMULATED_RE.sub('', out, count=1)
        # (e) Lot 1.6.074 CF-7 — lignes « étiquette : valeur » en tête (3 au plus), jamais tout le texte
        head = out
        for _ in range(_ANCHOR_LABEL_LINES_MAX):
            _s = head.lstrip('\r\n')
            _m = _TEMPORAL_ANCHOR_LABEL_LINE_RE.match(_s)
            if not _m:
                break
            head = _s[_m.end():]
        if head is not out and head.strip():
            out = head
        return out.lstrip('\n\r ') if out != text else out
    except Exception as _e:  # pragma: no cover — défensif, jamais de réponse cassée
        logger.warning("_strip_temporal_anchor_leak failed: %s", _e)
        return text


# V142.F-bis — borne dure du tampon de tête en streaming : le bloc/ligne fuité
# tient largement en < 200 chars. Au-delà, on flushe (anti-latence).
_ANCHOR_HEAD_CAP = 200


def _anchor_head_should_flush(head: str) -> bool:
    """V142.F-bis — True = on peut flusher la tête du stream ; False = continuer
    à bufferiser. Flush IMMÉDIAT (zéro latence) si la tête ne ressemble pas à une
    fuite : seules les réponses commençant par "Date" sont retenues le temps de
    vérifier/retirer la fuite, donc 0 impact UX sur les autres réponses."""
    h = head.lstrip()
    if not h:
        return False                                  # encore que du blanc → attendre
    if len(head) >= _ANCHOR_HEAD_CAP:
        return True                                   # cap atteint → flush
    low = h.lower()
    if not (low.startswith("date") or "date".startswith(low)):
        return True                                   # réponse normale → flush immédiat
    if ("\n" in h) or ("---" in h):
        return True                                   # terminateur explicite vu
    # Cas sans terminateur : la fuite est-elle déjà entièrement capturée (jour FR
    # reconnu) AVEC du vrai texte derrière ? Si oui, on flushe (strip retire la fuite).
    stripped = _strip_temporal_anchor_leak(head)
    return len(stripped) < len(head) and bool(stripped.strip())


def build_gemini_contents(history, message, detect_insulte_fn, max_messages: int | None = None,
                          fallback_texts=(), *, lang: str | None = None):
    """
    Process chat history into Gemini contents array.
    Strips insult exchanges, maps roles, deduplicates consecutive same-role messages.
    Returns the processed contents list and the (possibly trimmed) history.

    V131.F — `max_messages` (opt) override la troncature default
    `_MAX_HISTORY_MESSAGES`. Utilisé par `_prepare_chat_context_base` pour
    rebuilder `contents` avec 8 msgs en mode continuation Phase 0/AFFIRMATION.

    Lot Gemini 1 G10 — les messages assistant de repli (strict, sans chunk,
    `fallback_texts` du jeu) ne sont pas transmis à Gemini.
    """
    history = history or []
    _cap = max_messages if max_messages is not None else _MAX_HISTORY_MESSAGES
    if len(history) > _cap:
        logger.info("Gemini history truncated: %d → %d messages", len(history), _cap)
        history = history[-_cap:]
    if history and history[-1].role == "user" and history[-1].content == message:
        history = history[:-1]

    contents = []
    _skip_insult_response = False
    for msg in history:
        # Lot 1.6.083 (D083-16) — un message en détresse (6 langues) n'est jamais retiré, ni la réponse suivante.
        # A bis-3 — avec `lang` (langue du module), une contestation prioritaire (D083-4) non plus.
        if (msg.role == "user" and detect_insulte_fn(msg.content) and not detect_detresse_any(msg.content)
                and not (lang and is_priority_contest(msg.content, lang))):
            _skip_insult_response = True
            continue
        if msg.role == "assistant" and _skip_insult_response:
            _skip_insult_response = False
            continue
        _skip_insult_response = False
        if msg.role == "assistant" and _is_known_fallback(msg.content, fallback_texts):
            continue  # Lot Gemini 1 G10

        role = "user" if msg.role == "user" else "model"
        # V131.G — strip sponsor + tags techniques HYBRIDE des assistant messages
        # (cas terrain context-leak Q9 audit V131.G : grille générée recyclée
        # comme réponse à question méta-historique).
        if role == "model":
            content = _strip_sponsor_from_text(msg.content)
            content = _strip_hybride_tags(content)
        else:
            content = msg.content
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"][0]["text"] += "\n" + content
        else:
            contents.append({"role": role, "parts": [{"text": content}]})

    while contents and contents[0]["role"] == "model":
        contents.pop(0)

    return contents, history


# ═══════════════════════════════════════════════════════
# handle_chat — Gemini call + response extraction
# ═══════════════════════════════════════════════════════

async def call_gemini_and_respond(ctx, fallback, log_prefix, module, lang,
                                  message, page, sponsor_kwargs=None,
                                  breaker=None):
    """
    Gemini non-streaming call: send contents, extract text, handle errors.
    breaker: circuit breaker instance (pass module-level ref for test compat).
    Returns response dict.

    V131.A — Migration AI Studio httpx → google-genai SDK. ADC auth (pas de key).
    Try/except inline remplace _gemini_call_with_fallback (supprimé V131.A).
    """
    mode = ctx["mode"]
    _breaker = breaker or gemini_breaker

    def _fallback_dict(error_type):
        detail = {"circuit_open": "CircuitOpen", "timeout": "Timeout"}.get(error_type, error_type)
        log_from_meta(ctx.get("_chat_meta"), module, lang, message, is_error=True, error_detail=detail)
        source = "fallback_circuit" if error_type == "circuit_open" else "fallback"
        return {"response": _pick_fallback(ctx, fallback), "source": source, "mode": mode}

    # V131.A — breaker state check avant appel (ex-_breaker.call wrappait httpx.post)
    if _breaker.state == _breaker.OPEN:
        logger.warning(f"{log_prefix} Circuit breaker ouvert — fallback")
        return _fallback_dict("circuit_open")

    timeout = ctx.get("_timeout_gemini_chat", 10)  # V129.1: default 15→10
    config = types.GenerateContentConfig(
        system_instruction=ctx["system_prompt"],
        temperature=_get_temperature(ctx),
        max_output_tokens=1500,  # V131.F : 300→1500 (cohérence avec gemini.py:94 streaming, prompts ~12-15k tokens input)
        # V131.E HOTFIX — safety_settings BLOCK_ONLY_HIGH (réduit faux positifs SAFETY)
        # Cf. docs/DIAGNOSTIC_CHATBOT_STREAMING_TRONQUE.md
        safety_settings=_V131_E_SAFETY_SETTINGS_RELAX,
        # V131.E HOTFIX — thinking_budget=0 désactive le raisonnement interne gemini-2.5-flash
        # (root cause confirmée empiriquement : MAX_TOKENS tout=7 sur prompts lourds 12k tokens)
        thinking_config=types.ThinkingConfig(thinking_budget=0),
    )

    _ct = f"chat_{module}_sync"  # 1.6.067 — chemin non streamé, tracé séparément du flux SSE
    _t0 = time.monotonic()
    try:
        client = _get_client()
        response = await asyncio.wait_for(
            client.aio.models.generate_content(
                model=_VERTEX_MODEL_NAME,
                contents=ctx["contents"],
                config=config,
            ),
            timeout=timeout,
        )
    except CircuitOpenError:
        return _fallback_dict("circuit_open")
    except asyncio.TimeoutError:
        logger.warning(f"{log_prefix} Timeout Gemini Vertex ({timeout}s) — fallback")
        _breaker._record_failure()
        _track_error(_t0, _ct, lang)
        return _fallback_dict("timeout")
    except genai_errors.ClientError as e:
        if _is_rate_limit_error(e):
            logger.warning(f"{log_prefix} Vertex 429 ResourceExhausted — fallback")
        else:
            logger.warning(f"{log_prefix} Vertex ClientError {getattr(e, 'code', '?')}: {e}")
        _breaker._record_failure()
        _track_error(_t0, _ct, lang)
        return _fallback_dict("error")
    except genai_errors.ServerError as e:
        logger.warning(f"{log_prefix} Vertex ServerError {getattr(e, 'code', '?')}: {e}")
        _breaker._record_failure()
        _track_error(_t0, _ct, lang)
        return _fallback_dict("error")
    except genai_errors.APIError as e:
        logger.error(f"{log_prefix} Vertex APIError SDK: {type(e).__name__}: {e}")
        _breaker._record_failure()
        _track_error(_t0, _ct, lang)
        return _fallback_dict("error")
    except Exception as e:
        logger.error(f"{log_prefix} Exception inattendue Vertex: {type(e).__name__}: {e}")
        _track_error(_t0, _ct, lang)
        return _fallback_dict("error")

    _track_usage(_t0, response, _ct, lang)  # 1.6.067 — tokens comptés dès la réponse Vertex

    # Parse réponse SDK B
    try:
        text = (response.text or "").strip()
    except (ValueError, AttributeError):
        # SAFETY/RECITATION block : .text lève ValueError
        # SAFETY = pas un vrai succès métier, PAS de record_success
        logger.warning(f"{log_prefix} Vertex response blocked (SAFETY/RECITATION) — fallback")
        return _fallback_dict("error")

    # V131.A FIX — record_success dès que round-trip OK (indépendant contenu).
    # Correction Jyppy CC Max : un round-trip réussi n'est pas une failure
    # infrastructure si le contenu est vide. Sémantique préservée vs AVANT.
    _breaker._record_success()

    if not text:
        logger.warning(f"{log_prefix} Reponse Gemini vide — fallback")
        log_from_meta(ctx.get("_chat_meta"), module, lang, message, is_error=True, error_detail="EmptyResponse")
        return {"response": _pick_fallback(ctx, fallback), "source": "fallback", "mode": mode}

    text = _clean_response(text, out_lang=lang)  # Lot 1.6.087 (D3) — libellés internes FR hors FR
    if not text.strip():
        # Lot 1.6.087 (A4) — tout a été filtré : jamais de réponse vide. Repli de la branche EmptyResponse
        # (_pick_fallback), journalisé comme le repli « aucun morceau » du flux (error_detail NoChunks).
        _fb = _pick_fallback(ctx, fallback)
        logger.warning(f"{log_prefix} Reponse vide apres nettoyage — fallback")
        log_from_meta(ctx.get("_chat_meta"), module, lang, message, _fb, is_error=True, error_detail="NoChunks")
        return {"response": _fb, "source": "fallback", "mode": mode}
    text = _strip_temporal_anchor_leak(text)  # V142.F-bis — anti-fuite bloc ancrage
    text = _apply_empathy(ctx, text, lang)  # Lot 1.6.083 (D083-11) — après la fuite d'ancrage
    if ctx["insult_prefix"]:
        text = ctx["insult_prefix"] + "\n\n" + text
    # Lot 1.6.083 (D083-7 (b)) — ligne d'aide après la réponse (avant la ligne sponsor) ; les contrôles
    # anti-hallucination lisent le texte SANS la ligne d'aide (numéros d'aide hors contrôle), comme avant.
    _aide = _aide_detresse(ctx, text, lang)
    _aide_txt = ("\n\n" + _aide) if _aide else ""
    s_kwargs = sponsor_kwargs or {}
    sponsor_line = _get_sponsor_if_due(ctx["history"], **s_kwargs)
    _sponsor_txt = ("\n\n" + sponsor_line) if sponsor_line else ""
    _text_out = text + _aide_txt + _sponsor_txt  # texte livré et journalisé
    text += _sponsor_txt  # texte lu par les contrôles (inchangé)
    logger.info(f"{log_prefix} OK (page={page}, mode={mode})")
    _um = getattr(response, "usage_metadata", None)  # 1.6.055 — tokens jusqu'à chat_log
    _tin = _as_int(getattr(_um, "prompt_token_count", None), 0)
    _tout = _as_int(getattr(_um, "candidates_token_count", None), 0)
    _echoed = _is_known_fallback(text, (fallback,))  # Lot Gemini 1 G10
    log_from_meta(ctx.get("_chat_meta"), module, lang, message, _text_out, tokens_in=_tin, tokens_out=_tout,
                  is_error=_echoed, error_detail="EchoedFallback" if _echoed else None)

    # V100 R01 + V101 strict + V125 A2/A3: Anti-hallucination check
    _meta = ctx.get("_chat_meta") or {}
    _safe_replacement = _check_sql_number_hallucination(
        _meta.get("enrichment_context", ""), text,
        _meta.get("phase", ""), log_prefix,
        lang=_meta.get("lang", lang),
        history=ctx.get("history"),
        user_message=message,
    )
    if _safe_replacement:
        text = _safe_replacement
    # V126 3.5-A + V126.1 F3: Phase 0 post-hoc draw-date verification
    # (remplacement effectif sur path non-streaming, étoiles EM si game=em)
    # V141 A.4 Patch V131.G-bis Fix Hyp 3 — propage `enrichment_context` au call
    # site non-stream (gap dormant identifié au diag READ-ONLY 18/05 — Fix 1
    # `_DATA_TAG_RE` skip Phase 2/3/3-bis + Fix 3 future draw context tag skip
    # étaient inactifs ici car non passés depuis V141 A.4 Patch V131.G initial).
    _phase0_replace = await _recheck_phase0_draw_accuracy(
        text, _meta.get("phase", ""),
        _meta.get("lang", lang), log_prefix,
        get_tirage_fn=ctx.get("_get_tirage_fn"),
        game=ctx.get("_game", "loto"),
        enrichment_context=_meta.get("enrichment_context", ""),
    )
    if _phase0_replace:
        text = _phase0_replace
    # V126 4/5: Schema hallucination check — remplacement non-stream
    _schema_replace = _check_sql_schema_hallucination(
        text, log_prefix, lang=_meta.get("lang", lang),
    )
    if _schema_replace:
        text = _schema_replace
    # Lot 1.6.083 — texte livré : réponse + aide + sponsor ; après un remplacement, remplacement + aide
    if _safe_replacement or _phase0_replace or _schema_replace:
        return {"response": text + _aide_txt, "source": "gemini", "mode": mode}
    return {"response": _text_out, "source": "gemini", "mode": mode}


# V131.F — Fallback i18n standalone pour cas NoChunks (zéro chunk émis).
# Sémantique distincte du _FALLBACK_SUFFIX V131.E (gemini.py:154) qui suppose
# qu'on a déjà émis du texte ("Réponse interrompue"). Ici rien n'a été émis
# → message neutre type "indisponible momentanément, réessaie".
_NOCHUNKS_FALLBACK_I18N = {
    "fr": "🤖 Réponse momentanément indisponible. Réessaie ta question dans quelques secondes.",
    "en": "🤖 Response momentarily unavailable. Please retry your question in a few seconds.",
    "es": "🤖 Respuesta momentáneamente no disponible. Vuelve a intentar tu pregunta en unos segundos.",
    "pt": "🤖 Resposta momentaneamente indisponível. Tenta novamente a tua pergunta em alguns segundos.",
    "de": "🤖 Antwort momentan nicht verfügbar. Bitte versuche deine Frage in ein paar Sekunden erneut.",
    "nl": "🤖 Antwoord tijdelijk niet beschikbaar. Probeer je vraag over enkele seconden opnieuw.",
}


# V131.G — Fallback i18n strict mode : message user-facing quand le block
# anti-hallucination intercepte une réponse Gemini hallucinée (séquence
# draw-like inventée OU mismatch DB recheck OU schema halluciné).
# Distinct de _NOCHUNKS_FALLBACK_I18N (V131.F, "indisponible momentanément")
# et _FALLBACK_SUFFIX V131.E gemini.py:154 ("Réponse interrompue").
# Sémantique : "données non fiables détectées, reformule ta question".
_STRICT_BLOCK_FALLBACK_I18N = {
    "fr": "🤖 Je ne peux pas répondre avec certitude à cette question. Peux-tu reformuler ou poser une question plus précise ?",
    "en": "🤖 I cannot answer this question with certainty. Could you rephrase or ask a more specific question?",
    "es": "🤖 No puedo responder con certeza a esta pregunta. ¿Puedes reformular o hacer una pregunta más específica?",
    "pt": "🤖 Não posso responder com certeza a esta pergunta. Podes reformular ou fazer uma pergunta mais específica?",
    "de": "🤖 Ich kann diese Frage nicht mit Sicherheit beantworten. Kannst du sie umformulieren oder eine konkretere Frage stellen?",
    "nl": "🤖 Ik kan deze vraag niet met zekerheid beantwoorden. Kun je herformuleren of een specifiekere vraag stellen?",
}


# Lot Gemini 1 G10 — replis connus. Jamais renvoyés à Gemini dans l'historique, et une
# réponse Gemini qui en recopie un compte comme une erreur (cas 8453 : message strict
# recopié, réponse journalisée « réussie »).
_KNOWN_FALLBACK_TEXTS = tuple(_NOCHUNKS_FALLBACK_I18N.values()) + tuple(_STRICT_BLOCK_FALLBACK_I18N.values())


def _is_known_fallback(text: str, extra=()) -> bool:
    """Vrai si `text` commence par un message de repli connu (ou par l'un de `extra`)."""
    t = (text or "").strip()
    if not t:
        return False
    return any(t.startswith(fb) for fb in _KNOWN_FALLBACK_TEXTS + tuple(f for f in extra if f))


def _pick_fallback(ctx: dict, fallback: str) -> str:
    """Lot Gemini 1 G5 — la grille du moteur survit à un échec Gemini (repli grille si présent)."""
    return ctx.get("_grid_fallback") or fallback


def _run_check4(response: str, meta: dict, ctx: dict, lang: str, message: str, log_prefix: str) -> list:
    """Lot 1.6.065 — contrôle 4 (journal ; jamais d'exception vers le flux).

    Ne lit que les blocs du TOUR COURANT (`_chat_meta["enrichment_context"]`, posés par le
    code), jamais l'historique ni les tags écrits dans la réponse.
    """
    try:
        return check_number_stats(
            response, meta.get("enrichment_context", ""),
            phase=meta.get("phase", ""), lang=meta.get("lang", lang),
            game=ctx.get("_game", "loto"), user_message=message,
            draw_count=ctx.get("_draw_count"), engine_turn_grids=ctx.get("_engine_turn_grids"),
            log_prefix=log_prefix,
        )
    except Exception as e:  # le contrôle ne doit jamais casser la réponse
        logger.warning("%s CHECK4 failed: %s", log_prefix, e)
        return []


# V143 — Retries 429 du stream chat (pattern V129.1, cf. services/gemini.py :
# backoff 2·2^n + jitter, cap 12s, garde anti-double-émission _yielded_any).
# Appliqué UNIQUEMENT au vrai stream_gemini_chat (identity gate dans
# stream_and_respond) — les stream_fn de test gardent la signature historique.
_STREAM_MAX_RETRIES_429 = 2

# Lot 1.6.079 (D1) — relance stricte après troncature : une seule tentative complète en plus, si le
# disjoncteur n'est pas ouvert et si moins de 10 s se sont écoulées depuis le début de la 1re tentative
# (horloge monotone, départ = appel du flux). Attente 2 s + U(0, 1 s) (V143 / 1.6.078).
_STRICT_RETRY_TIME_CAP = 10.0
_STRICT_RETRY_BACKOFF_BASE = 2.0
_STRICT_RETRY_JITTER_MAX = 1.0


def _strict_retry_clock() -> float:
    """Horloge du plafond de relance stricte (fonction dédiée : figée par les tests)."""
    return time.monotonic()


def _strict_breaker_open(breaker, log_prefix, cause, when) -> bool:
    """1.6.079 (D1, correction C2) — disjoncteur ouvert ? Même test que la relance SQL du 078
    (`breaker.state == breaker.OPEN`, base_chat_sql.generate_sql_with_429_retry). La lecture de
    `state` peut faire passer OPEN → HALF_OPEN à l'échéance (GeminiCircuitBreaker.state) : HALF_OPEN
    n'est pas « ouvert », la relance est alors permise, comme au 078. Disjoncteur illisible (attribut
    absent, exception) = traité comme ouvert : pas de relance, repli."""
    try:
        is_open = breaker.state == breaker.OPEN
    except Exception as e:
        logger.warning("%s [STREAM] truncated (%s) — retry skipped: circuit state unreadable %s (%s: %s)",
                       log_prefix, cause, when, type(e).__name__, e)
        return True
    if is_open:
        logger.warning("%s [STREAM] truncated (%s) — retry skipped: circuit open %s", log_prefix, cause, when)
    return is_open


async def _strict_truncation_retry(ctx, stream, lang, call_type, log_prefix, cause, started_at):
    """1.6.079 (D1) — mode strict, flux tronqué après émission (rien n'a été montré au visiteur).

    Une seule relance complète, sans relances V143 (max_retries=0) ni relance de démarrage
    (start_timeout_retries=0). Disjoncteur du chat (`services.gemini.gemini_breaker`) lu avant et
    après l'attente (_strict_breaker_open : ouvert ou illisible → pas de relance). Plafond 10 s depuis
    le début de la 1re tentative, attente 2 s + U(0, 1 s). Renvoie (morceaux nettoyés, morceaux
    bruts, usage de la relance) si la relance aboutit sans troncature, sinon None (l'appelant envoie
    le repli). Toute exception de la relance est interceptée (→ None), sauf l'annulation
    (CancelledError), jamais interceptée.
    """
    from services import gemini as _gemini_mod  # disjoncteur lu au moment de la relance (patchable)
    breaker = getattr(_gemini_mod, "gemini_breaker", None)
    if _strict_breaker_open(breaker, log_prefix, cause, "before backoff"):
        return None
    elapsed = _strict_retry_clock() - started_at
    if elapsed >= _STRICT_RETRY_TIME_CAP:
        logger.warning("%s [STREAM] truncated (%s) — retry skipped: %.1fs elapsed (cap %.0fs)",
                       log_prefix, cause, elapsed, _STRICT_RETRY_TIME_CAP)
        return None
    backoff = _STRICT_RETRY_BACKOFF_BASE + random.uniform(0, _STRICT_RETRY_JITTER_MAX)
    logger.info("%s [STREAM] truncated (%s) — strict retry in %.1fs", log_prefix, cause, backoff)
    await asyncio.sleep(backoff)
    if _strict_breaker_open(breaker, log_prefix, cause, "after backoff"):
        return None
    box, usage = {}, {}
    buf = StreamBuffer(out_lang=lang)  # Lot 1.6.087 (D3)
    chunks, raw = [], []
    try:
        async for chunk in stream(
            ctx["_http_client"], ctx["gem_api_key"], ctx["system_prompt"],
            ctx["contents"], timeout=ctx.get("_timeout_gemini_stream", 10),
            call_type=call_type, lang=lang, temperature=_get_temperature(ctx),
            max_retries=0, failure_box=box, usage_box=usage, start_timeout_retries=0,
        ):
            raw.append(chunk)
            safe = buf.add_chunk(chunk)
            if safe:
                chunks.append(safe)
    except Exception as e:  # CircuitOpenError, délai de démarrage, autre : repli
        logger.warning("%s [STREAM] strict retry failed (%s): %s", log_prefix, type(e).__name__, e)
        return None
    rest = buf.flush(truncated=bool(box.get("truncated")))
    if rest:
        chunks.append(rest)
    if box.get("truncated") or not chunks:
        logger.warning("%s [STREAM] strict retry failed (%s)", log_prefix,
                       box.get("truncated") or box.get("cause") or "NoChunks")
        return None
    logger.info("%s [STREAM] truncated → retry OK (cause=%s)", log_prefix, cause)
    return chunks, raw, usage


# ═══════════════════════════════════════════════════════
# handle_chat_stream — SSE streaming loop
# ═══════════════════════════════════════════════════════

async def stream_and_respond(ctx, fallback, log_prefix, module, lang,
                             message, page, call_type, sponsor_kwargs=None,
                             stream_fn=None):
    """
    Async generator — SSE streaming loop with fallback handling.
    stream_fn: streaming function (pass module-level ref for test compat).
    Yields SSE event strings.
    """
    mode = ctx["mode"]
    _stream_chunks = []
    _raw_parts = []  # 1.6.079 (D10) — texte brut de Gemini, avant filtrage (mesure TagLeak)
    # 1.6.080 (D17, art. 50(2)) — vrai dès qu'un texte rédigé par Gemini a été envoyé au client (hors préfixe
    # d'insulte et ligne sponsor, statiques). Porté par le champ ai_generated de l'événement final (is_done).
    _ai_emitted = False
    _stream = stream_fn or stream_gemini_chat

    # V143 — retry 429 + error_detail différencié : kwargs passés UNIQUEMENT au
    # vrai stream_gemini_chat (identity gate) → les stream_fn de test (signature
    # historique, tests V131.G/V142.F-bis) restent intacts, zéro TypeError.
    _failure_box = {}
    _usage_box = {}  # 1.6.055 — tokens de la réponse finale, remontés jusqu'à chat_log
    _stream_extra_kwargs = {}
    if _stream is stream_gemini_chat:
        _stream_extra_kwargs["max_retries"] = _STREAM_MAX_RETRIES_429
        _stream_extra_kwargs["failure_box"] = _failure_box
        _stream_extra_kwargs["usage_box"] = _usage_box

    # V131.G — Buffer mode opt-in via ctx flag (set par chat_pipeline_shared
    # depuis env var STRICT_HALLUCINATION_BLOCK lue au module-load via
    # _env_bool pattern V134). Quand activé, accumule tous chunks SANS yield,
    # exécute les checks anti-hallucination, puis yield d'un coup (replacement
    # si halluci détectée, contenu original sinon).
    _strict_block = ctx.get("_strict_hallucination_block", False)

    try:
        if ctx["insult_prefix"] and not _strict_block:
            # V131.G — En buffer mode, le insult_prefix est différé pour
            # garantir que le check anti-hallucination s'exécute avant le
            # premier yield user-facing. Compromis UX accepté pour le mode strict.
            yield sse_event({
                "chunk": ctx["insult_prefix"] + "\n\n",
                "source": "gemini", "mode": mode, "is_done": False,
            })

        has_chunks = False
        _buf = StreamBuffer(out_lang=lang)  # Lot 1.6.087 (D3) — libellés internes FR hors FR
        # V142.F-bis — tampon de tête anti-fuite ancrage (mode normal uniquement).
        # En buffer mode (V131.G strict), tout passe par _stream_chunks/_full_response.
        # Lot 1.6.083 (D083-11) — même tampon, sans second tampon : quand le bloc de contestation a été
        # injecté, la tête est aussi retenue jusqu'à la décision sur l'empathie d'ouverture. Ordre : fuite
        # d'ancrage d'abord (V142.F-bis, en tête absolue), puis empathie sur la tête déjà nettoyée ; une tête
        # qui relève des deux est donc retenue tant que l'un des deux contrôles le demande.
        _head_buf = ""
        _head_flushed = False
        _emp = _empathy_active(ctx)

        _t_first_attempt = _strict_retry_clock()  # 1.6.079 (D1) — départ du plafond de relance stricte
        async for chunk in _stream(
            ctx["_http_client"], ctx["gem_api_key"], ctx["system_prompt"],
            ctx["contents"], timeout=ctx.get("_timeout_gemini_stream", 10),  # V129.1
            call_type=call_type, lang=lang,
            temperature=_get_temperature(ctx),
            **_stream_extra_kwargs,  # V143 — retry 429 + failure_box (identity gate)
        ):
            _raw_parts.append(chunk)
            safe = _buf.add_chunk(chunk)
            if not safe:
                continue
            has_chunks = True
            _stream_chunks.append(safe)
            if _strict_block:
                continue  # V131.G — buffer mode : aucun yield avant checks anti-hallu
            # ── V142.F-bis — head-guard anti-fuite ancrage (mode normal) ──
            if not _head_flushed:
                _head_buf += safe
                if not _anchor_head_should_flush(_head_buf):
                    continue
                _clean_head = _strip_temporal_anchor_leak(_head_buf)
                if _emp:  # Lot 1.6.083 (D083-11) — None : la décision demande plus de texte
                    _emp_dec = empathy_opening(_clean_head, final=False)
                    if _emp_dec is None:
                        continue
                    _clean_head = _emp_dec[0]
                _head_flushed = True
                if _clean_head:
                    _ai_emitted = True
                    yield sse_event({
                        "chunk": _clean_head, "source": "gemini", "mode": mode, "is_done": False,
                    })
                continue
            _ai_emitted = True
            yield sse_event({
                "chunk": safe, "source": "gemini", "mode": mode, "is_done": False,
            })

        # 1.6.079 (D1/D2) — flux interrompu APRÈS émission côté Gemini (vrai stream_gemini_chat seul)
        _truncated = _failure_box.get("truncated")
        _remaining = _buf.flush(truncated=bool(_truncated))
        if _remaining:
            has_chunks = True
            _stream_chunks.append(_remaining)
            if not _strict_block:
                if not _head_flushed:
                    _head_buf += _remaining  # V142.F-bis — encore en tête → ajoute au tampon
                else:
                    _ai_emitted = True
                    yield sse_event({
                        "chunk": _remaining, "source": "gemini", "mode": mode, "is_done": False,
                    })

        # V142.F-bis — flush final de la tête si jamais émise (réponse < cap, pas de terminateur)
        if not _strict_block and not _head_flushed and has_chunks:
            _head_flushed = True
            _clean_head = _strip_temporal_anchor_leak(_head_buf)
            if _emp and not _truncated:  # Lot 1.6.083 (D083-11) — jamais sur un flux interrompu
                _clean_head = empathy_opening(_clean_head, final=True)[0]
            if _clean_head:
                _ai_emitted = True
                yield sse_event({
                    "chunk": _clean_head, "source": "gemini", "mode": mode, "is_done": False,
                })

        if not has_chunks:
            # V131.F — yield fallback i18n lang-aware (était fallback FR hardcodé)
            # Lot Gemini 1 G5 — repli grille en priorité si la phase G a produit une grille
            _i18n_fb = _pick_fallback(ctx, _NOCHUNKS_FALLBACK_I18N.get(lang, _NOCHUNKS_FALLBACK_I18N["fr"]))
            # V143 #3 — error_detail différencié : Vertex429 (DSQ rate limit) /
            # InterChunkTimeout (1er-token ou inter-chunk, zéro émis) / VertexError
            # (4xx-5xx zéro émis) / NoChunks (vrai zéro-token sans erreur).
            # 1.6.079 : Gemini a émis mais tout a été filtré puis le flux s'est interrompu → Stream*.
            # Correction C6 : la troncature prime sur une « cause » éventuelle. stream_gemini_chat n'efface
            # jamais failure_box["cause"], mais ne la pose qu'aux sorties terminales (jamais avant un
            # `continue` de relance) : les deux ne coexistent pas aujourd'hui, l'ordre est défensif.
            _err_detail = _truncated or _failure_box.get("cause") or "NoChunks"
            log_from_meta(ctx.get("_chat_meta"), module, lang, message, _i18n_fb, is_error=True, error_detail=_err_detail)
            yield sse_event({
                "chunk": _i18n_fb,
                "source": "fallback", "mode": mode, "is_done": True,
                "ai_generated": False,  # 1.6.080 (D17) — repli « aucun morceau » (statique)
            })
            return

        if _truncated and not _strict_block:
            # 1.6.079 (D2) — mode normal : le texte déjà envoyé reste affiché ; événement final
            # « interrupted » (hors texte journalisé, hors invariant), pas de sponsor, is_error=1.
            logger.warning(f"{log_prefix} [STREAM] truncated ({_truncated}) — interrupted event sent")
            yield sse_event({
                "chunk": "", "source": "gemini", "mode": mode, "is_done": True, "interrupted": True,
                "ai_generated": _ai_emitted,  # 1.6.080 (D17) — texte partiel de Gemini déjà affiché
            })
            _trunc_text = _strip_temporal_anchor_leak("".join(_stream_chunks))
            if _has_tag_leak("".join(_raw_parts)):
                logger.warning(f"{log_prefix} [STREAM] tag leak filtered")
            log_from_meta(ctx.get("_chat_meta"), module, lang, message, _trunc_text,
                          tokens_in=_usage_box.get("tokens_in", 0), tokens_out=_usage_box.get("tokens_out", 0),
                          is_error=True, error_detail=_truncated)
            return

        if _truncated and _strict_block:
            # 1.6.079 (D1) — mode strict : rien n'a été montré. Texte tronqué jeté ; une relance
            # encadrée, sinon repli de saturation (_NOCHUNKS_FALLBACK_I18N, 6 langues).
            _retry = await _strict_truncation_retry(
                ctx, _stream, lang, call_type, log_prefix, _truncated, _t_first_attempt)
            if _retry is None:
                _i18n_fb = _pick_fallback(ctx, _NOCHUNKS_FALLBACK_I18N.get(lang, _NOCHUNKS_FALLBACK_I18N["fr"]))
                logger.warning(f"{log_prefix} [STREAM] truncated ({_truncated}) — fallback")
                log_from_meta(ctx.get("_chat_meta"), module, lang, message, _i18n_fb,
                              is_error=True, error_detail=_truncated)
                yield sse_event({
                    "chunk": _i18n_fb, "source": "fallback", "mode": mode, "is_done": True,
                    "ai_generated": False,  # 1.6.080 (D17) — repli de saturation strict (statique)
                })
                return
            _stream_chunks, _raw_parts, _retry_usage = _retry
            # Correction C7 — tokens journalisés = 1re tentative tronquée (si son usage a été rempli :
            # délai inter-morceaux oui, 429 / 5xx non) + relance
            _usage_box = {
                k: _usage_box.get(k, 0) + _retry_usage.get(k, 0) for k in ("tokens_in", "tokens_out")
            }

        # V142.F-bis — strip fuite ancrage : cohérence logs + checks strict + replay strict
        _full_response = _strip_temporal_anchor_leak("".join(_stream_chunks))
        # Lot 1.6.083 (D083-11) — même fonction qu'en non-flux : en mode normal, le texte obtenu est celui
        # déjà émis par le tampon de tête (journal cohérent) ; en mode strict, c'est le texte qui sera émis.
        _full_response = _apply_empathy(ctx, _full_response, lang)
        _tag_leak = _has_tag_leak("".join(_raw_parts))  # 1.6.079 (D10) — sur la réponse livrée
        _meta = ctx.get("_chat_meta") or {}

        # V131.G — checks anti-hallucination AVANT yield en buffer mode.
        # Sur path normal (V131.F préservé) : checks restent log-only après yield.
        if _strict_block:
            _block_replacement = None  # message safe à yield si hallucination détectée

            # Check 1 : numéros inventés / context-leak (V99 + V125 A2/A3)
            _safe_repl = _check_sql_number_hallucination(
                _meta.get("enrichment_context", ""), _full_response,
                _meta.get("phase", ""), log_prefix,
                lang=_meta.get("lang", lang),
                history=ctx.get("history"),
                user_message=message,
            )
            if _safe_repl:
                _block_replacement = _safe_repl
                logger.warning(
                    "%s V131.G STRICT_BLOCK: HALLUCINATION_INVENTED detected, blocking stream",
                    log_prefix,
                )

            # Check 2 : Phase 0/1/T post-hoc draw-date verification (V126 + V131.G)
            # V141 A.4 PATCH V131.G : `enrichment_context` propagé pour Fix 1 + Fix 3.
            if not _block_replacement:
                try:
                    _phase0_repl = await _recheck_phase0_draw_accuracy(
                        _full_response, _meta.get("phase", ""),
                        _meta.get("lang", lang), log_prefix,
                        get_tirage_fn=ctx.get("_get_tirage_fn"),
                        game=ctx.get("_game", "loto"),
                        enrichment_context=_meta.get("enrichment_context", ""),
                    )
                    if _phase0_repl:
                        _block_replacement = _phase0_repl
                        logger.warning(
                            "%s V131.G STRICT_BLOCK: PHASE_DRAW_MISMATCH detected, blocking stream",
                            log_prefix,
                        )
                except Exception as _e:
                    logger.warning("%s V131.G strict_block recheck failed: %s", log_prefix, _e)

            # Check 3 : schema hallucination (V126 4/5)
            if not _block_replacement:
                _schema_repl = _check_sql_schema_hallucination(
                    _full_response, log_prefix, lang=_meta.get("lang", lang),
                )
                if _schema_repl:
                    _block_replacement = _schema_repl
                    logger.warning(
                        "%s V131.G STRICT_BLOCK: SCHEMA_HALLUCINATION detected, blocking stream",
                        log_prefix,
                    )

            # Lot 1.6.065 — Contrôle 4 : toujours journalisé ; bloquant seulement si
            # STRICT_STAT_CHECK=true (flag OFF : la réponse n'est modifiée en rien).
            _check4 = _run_check4(_full_response, _meta, ctx, lang, message, log_prefix)
            if _check4 and ctx.get("_strict_stat_check") and not _block_replacement:
                _block_replacement = _check4[0].get("check", "CHECK4")
                logger.warning(
                    "%s STRICT_STAT_CHECK: %d écart(s) (%s), blocking stream",
                    log_prefix, len(_check4), _block_replacement,
                )

            if _block_replacement:
                # Hallucination détectée — yield message i18n strict mode au lieu du buffer
                # Lot Gemini 1 G5 (Q4) — grille générée : repli grille à la place du message strict
                _strict_msg = _pick_fallback(
                    ctx, _STRICT_BLOCK_FALLBACK_I18N.get(lang, _STRICT_BLOCK_FALLBACK_I18N["fr"]))
                _aide = _aide_detresse(ctx, _strict_msg, lang)  # Lot 1.6.083 (D083-7 (b)) — mode strict
                if _aide:
                    _strict_msg += "\n\n" + _aide
                log_from_meta(
                    ctx.get("_chat_meta"), module, lang, message, _strict_msg,
                    is_error=True, error_detail="StrictHallucinationBlock",
                    tokens_in=_usage_box.get("tokens_in", 0), tokens_out=_usage_box.get("tokens_out", 0),
                )
                yield sse_event({
                    "chunk": _strict_msg, "source": "fallback", "mode": mode, "is_done": True,
                    "ai_generated": False,  # 1.6.080 (D17) — repli strict / grille du moteur (statique)
                })
                return
            # Pas d'hallucination — yield insult_prefix différé puis réponse nettoyée.
            # V142.F-bis : _full_response est déjà strippé (anti-fuite ancrage) ci-dessus ;
            # en buffer mode tout est dispo → un seul yield du texte complet nettoyé.
            if ctx["insult_prefix"]:
                yield sse_event({
                    "chunk": ctx["insult_prefix"] + "\n\n",
                    "source": "gemini", "mode": mode, "is_done": False,
                })
            _ai_emitted = True
            yield sse_event({
                "chunk": _full_response, "source": "gemini", "mode": mode, "is_done": False,
            })

        # ── Lot 1.6.083 (D083-7 (b)) — ligne d'aide après le flush (modèle de la ligne sponsor ;
        # StreamBuffer inchangé), commun aux 2 paths, avant la ligne sponsor ; dédoublonnée sur la réponse.
        _aide = _aide_detresse(ctx, _full_response, lang)
        if _aide:
            yield sse_event({
                "chunk": "\n\n" + _aide,
                "source": "gemini", "mode": mode, "is_done": False,
            })

        # ── Sponsor + done event (commun aux 2 paths) ──
        s_kwargs = sponsor_kwargs or {}
        sponsor_line = _get_sponsor_if_due(ctx["history"], **s_kwargs)
        if sponsor_line:
            yield sse_event({
                "chunk": "\n\n" + sponsor_line,
                "source": "gemini", "mode": mode, "is_done": False,
            })

        yield sse_event({
            "chunk": "", "source": "gemini", "mode": mode, "is_done": True,
            # 1.6.080 (D17) — faux si la réponse livrée n'est que le repli F05 (bloc de code retiré, statique)
            "ai_generated": _ai_emitted and _full_response.strip() not in _CODE_FALLBACK.values(),
        })
        _echoed = _is_known_fallback(_full_response, (fallback,))  # Lot Gemini 1 G10
        if _tag_leak:
            logger.warning(f"{log_prefix} [STREAM] tag leak filtered")  # 1.6.079 (D10)
        log_from_meta(ctx.get("_chat_meta"), module, lang, message,
                      _full_response + (("\n\n" + _aide) if _aide else ""),  # 1.6.083 — aide journalisée
                      tokens_in=_usage_box.get("tokens_in", 0), tokens_out=_usage_box.get("tokens_out", 0),
                      is_error=_echoed, error_detail="EchoedFallback" if _echoed else None,
                      tag_leak=_tag_leak)

        # V96+V101+V125 A2/A3: Anti-hallucination check — log-only on streaming path
        # (stream already sent to client, cannot be replaced).
        # V131.G : en strict mode, ces checks ont déjà été exécutés au-dessus
        # avant yield → skip ici pour éviter double-log.
        if not _strict_block:
            _check_sql_number_hallucination(
                _meta.get("enrichment_context", ""), _full_response,
                _meta.get("phase", ""), log_prefix,
                lang=_meta.get("lang", lang),
                history=ctx.get("history"),
                user_message=message,
            )
            # V126 3.5-A + V126.1 F3: Phase 0 post-hoc draw-date verification —
            # LOG-ONLY on stream (stream déjà émis, cannot replace).
            # V141 A.4 PATCH V131.G : `enrichment_context` propagé pour Fix 1 + Fix 3.
            try:
                await _recheck_phase0_draw_accuracy(
                    _full_response, _meta.get("phase", ""),
                    _meta.get("lang", lang), log_prefix,
                    get_tirage_fn=ctx.get("_get_tirage_fn"),
                    game=ctx.get("_game", "loto"),
                    enrichment_context=_meta.get("enrichment_context", ""),
                )
            except Exception as _e:
                logger.warning("%s V126 3.5-A stream recheck failed: %s", log_prefix, _e)
            # V126 4/5: Schema hallucination check — LOG-ONLY sur stream (déjà émis)
            _check_sql_schema_hallucination(
                _full_response, log_prefix, lang=_meta.get("lang", lang),
            )
            # Lot 1.6.065 — Contrôle 4 : LOG-ONLY (flux déjà émis, buffer strict inactif)
            _run_check4(_full_response, _meta, ctx, lang, message, log_prefix)
        logger.info(f"{log_prefix} Stream OK (page={page}, mode={mode})")

    except CircuitOpenError:
        logger.warning(f"{log_prefix} Circuit breaker ouvert — fallback")
        log_from_meta(ctx.get("_chat_meta"), module, lang, message, is_error=True, error_detail="CircuitOpen")
        yield sse_event({
            "chunk": _pick_fallback(ctx, fallback),
            "source": "fallback_circuit", "mode": mode, "is_done": True,
            "ai_generated": _ai_emitted,  # 1.6.080 (D17) — vrai seulement si du texte Gemini a précédé le repli
        })
    except (asyncio.TimeoutError, httpx.TimeoutException):
        # V131.A : stream_gemini_chat lève asyncio.TimeoutError (ex-httpx.TimeoutException).
        # Catch les 2 pour defense-in-depth (httpx conservé si re-régression future).
        logger.warning(f"{log_prefix} Timeout Gemini (stream) — fallback")
        log_from_meta(ctx.get("_chat_meta"), module, lang, message, is_error=True, error_detail="Timeout")
        yield sse_event({
            "chunk": _pick_fallback(ctx, fallback),
            "source": "fallback", "mode": mode, "is_done": True,
            "ai_generated": _ai_emitted,  # 1.6.080 (D17)
        })
    except Exception as e:
        logger.error(f"{log_prefix} Erreur streaming: {e}")
        log_from_meta(ctx.get("_chat_meta"), module, lang, message, is_error=True, error_detail=str(e)[:255])
        yield sse_event({
            "chunk": _pick_fallback(ctx, fallback),
            "source": "fallback", "mode": mode, "is_done": True,
            "ai_generated": _ai_emitted,  # 1.6.080 (D17)
        })


# ═══════════════════════════════════════════════════════
# Pitch JSON parsing
# ═══════════════════════════════════════════════════════

def parse_pitch_json(text):
    """
    Clean backticks and parse pitch JSON from Gemini.
    Returns (pitchs_list, error_dict_or_None).
    """
    clean = text.strip()
    if clean.startswith("```"):
        clean = clean.split("\n", 1)[1] if "\n" in clean else clean[3:]
        if clean.endswith("```"):
            clean = clean[:-3]
        clean = clean.strip()

    try:
        result = json.loads(clean)
        pitchs = result.get("pitchs", [])
    except (json.JSONDecodeError, AttributeError):
        return None, {
            "success": False, "data": None,
            "error": "Gemini: JSON mal formé",
            "status_code": 502,
        }

    pitchs = [_strip_non_latin(p) if isinstance(p, str) else p for p in pitchs]
    return pitchs, None


# ═══════════════════════════════════════════════════════
# handle_pitch — common pipeline
# ═══════════════════════════════════════════════════════

# V131.A — Retry calibration préservée V129.1 (réimplémentée inline car
# circuit_breaker.call(max_retries) applicable uniquement sur httpx.post).
_V129_PITCH_RETRY_BACKOFF_BASE = 2.0   # seconds (V129.1)
_V129_PITCH_RETRY_CAP_TOTAL = 14.0     # seconds (V129.1)
_V129_PITCH_RETRY_JITTER_MAX = 1.0     # seconds (V129.1 equal jitter)


async def handle_pitch_common(grilles_data, http_client, lang,
                              context_coro,
                              load_prompt_fn, prompt_name,
                              log_prefix, breaker=None,
                              timeout_context=30,
                              # V131.A.3 — default 10s conservé (test_v129_1_calibration.py:181).
                              # Call sites pitch DOIVENT override à 45s (V131.A.2 max_output_tokens=8000
                              # dépasse 10s avec gemini-2.5-flash → timeout Vertex → 503).
                              # Cf. docs/DIAGNOSTIC_V131_A_2_503_PITCH.md
                              timeout_gemini=10,  # V129.1: 15→10
                              max_retries: int = 0,
                              call_type: str = "pitch"):  # 1.6.067 — pitch_loto / pitch_em (gemini_tracking)
    """
    Common pitch pipeline after validation.
    context_coro: awaitable that returns the stats context string.
    Calls context_coro → load_prompt → Gemini Vertex → parse JSON.
    Returns result dict.

    V127 — Cache hit short-circuit : si grilles_data + lang + prompt_name déjà
    vus dans les 24h, retourne le payload caché (skip context_coro + Gemini).
    Marqué `from_cache: True` pour observabilité admin/tests. Ne cache QUE
    les succès.

    V131.A — Migration google-genai SDK + retry V129.1 inline (2/4/8s +
    jitter [0,1s] + cap total 14s + CB check per-iter), remplace
    circuit_breaker.call(max_retries). Le paramètre `http_client` est ignoré
    (ADC auth).
    """
    _ = http_client  # noqa: F841  # V131.A DEPRECATED — paramètre ignoré (signature rétrocompat)

    # V127 — Cache hit short-circuit
    _cached = pitch_cache.get(grilles_data, lang, prompt_name)
    if _cached:
        return {**_cached, "from_cache": True}

    try:
        context = await asyncio.wait_for(context_coro, timeout=timeout_context)
    except asyncio.TimeoutError:
        logger.error(f"{log_prefix} Timeout {timeout_context}s contexte stats")
        return {"success": False, "data": None, "error": "Service temporairement indisponible", "status_code": 503}
    except Exception as e:
        logger.warning(f"{log_prefix} Erreur contexte stats: {e}")
        return {"success": False, "data": None, "error": "Erreur données statistiques", "status_code": 500}

    if not context:
        return {"success": False, "data": None, "error": "Impossible de préparer le contexte", "status_code": 500}

    system_prompt = load_prompt_fn(prompt_name)
    if not system_prompt:
        logger.error(f"{log_prefix} Prompt pitch introuvable")
        return {"success": False, "data": None, "error": "Prompt pitch introuvable", "status_code": 500}

    _breaker = breaker or gemini_breaker
    # V131.A.2 HOTFIX — max_output_tokens 1500 → 8000 : bug prod déterministe
    # confirmé 1h14 post-deploy V131 Release 1.6.017 (13:43 local / 11:43 UTC).
    # Pitch-grilles 502 systématique n=1 ET n=3 grilles, JSON tronqué
    # finish_reason=MAX_TOKENS. V131.A.1 (1500) validé en TEST LOCAL n=1
    # uniquement — prompts prod EM + pattern multi-grilles non testés =
    # bug latent découvert en prod.
    # Nouveau budget : ~1500 tokens/grille × 5 grilles (max générateur EM)
    # + ~500 tokens JSON header/footer = 8000 tokens cible.
    # Plafond gemini-2.5-flash = 8192 → marge sécurité 192 tokens.
    # Coût identique (Vertex AI facture au token effectif, pas à
    # max_output_tokens). Couvre la totalité gamme n=1 à n=5 sans risque
    # troncature. V131.D refactorera en calcul dynamique 1500 × nb_grilles
    # si besoin d'aller au-delà de 5 grilles ou optimiser latence.
    config = types.GenerateContentConfig(
        system_instruction=system_prompt,
        temperature=0.9,
        max_output_tokens=8000,
        # V131.E HOTFIX — safety_settings BLOCK_ONLY_HIGH (réduit faux positifs SAFETY)
        # Cf. docs/DIAGNOSTIC_CHATBOT_STREAMING_TRONQUE.md
        safety_settings=_V131_E_SAFETY_SETTINGS_RELAX,
        # V131.E HOTFIX — thinking_budget=0 désactive le raisonnement interne gemini-2.5-flash
        # (évite gaspillage tokens sur le budget 8000 + latence additionnelle inutile pour JSON pitch)
        thinking_config=types.ThinkingConfig(thinking_budget=0),
    )

    # V131.A — retry V129.1 inline : 2/4/8s backoff + jitter [0,1s] + cap 14s
    # + CB check per-iter. Retry UNIQUEMENT sur ClientError 429. Autres
    # erreurs = 1 attempt (timeout/5xx/APIError = différent failure mode).
    _retry_start = time.monotonic()
    response_vertex = None
    last_error = "error"

    for attempt in range(max_retries + 1):
        # CB state check — respect OPEN set by concurrent failures
        if _breaker.state == _breaker.OPEN:
            logger.warning(f"{log_prefix} Circuit breaker ouvert — fallback")
            return {"success": False, "data": None, "error": "Service Gemini temporairement indisponible", "status_code": 503}

        # V129.1 cap total 14s
        if attempt > 0 and time.monotonic() - _retry_start >= _V129_PITCH_RETRY_CAP_TOTAL:
            logger.info(f"{log_prefix} [V129_1_RETRY] cap total=14s exhausted before attempt={attempt}")
            _breaker._record_failure()  # 1.6.069 — aligné sur la sortie sœur « no budget left »
            last_error = "timeout"      # 1.6.069 — 503 « Timeout Gemini » au lieu de 500
            break

        try:
            client = _get_client()
            response_vertex = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=_VERTEX_MODEL_NAME,
                    contents=[{"role": "user", "parts": [{"text": context}]}],
                    config=config,
                ),
                timeout=timeout_gemini,
            )
            # Succès — sortie boucle
            _breaker._record_success()
            break
        except CircuitOpenError:
            return {"success": False, "data": None, "error": "Service Gemini temporairement indisponible", "status_code": 503}
        except genai_errors.ClientError as e:
            if _is_rate_limit_error(e) and attempt < max_retries:
                # V128→V129.1 : retry on 429 if budget remaining. Backoff 2/4/8s + jitter.
                backoff = (
                    _V129_PITCH_RETRY_BACKOFF_BASE * (2 ** attempt)
                    + random.uniform(0, _V129_PITCH_RETRY_JITTER_MAX)
                )
                remaining = _V129_PITCH_RETRY_CAP_TOTAL - (time.monotonic() - _retry_start)
                if remaining <= 0:
                    logger.info(f"{log_prefix} [V129_1_RETRY] no budget left at attempt={attempt}")
                    _breaker._record_failure()
                    last_error = "timeout"
                    break
                backoff = min(backoff, remaining)
                logger.info(
                    "%s [V129_1_RETRY] attempt=%d/%d 429, backoff=%.1fs",
                    log_prefix, attempt + 1, max_retries, backoff,
                )
                await asyncio.sleep(backoff)
                continue
            # Non-429 ClientError OR 429 retry exhausted
            if _is_rate_limit_error(e):
                logger.warning(f"{log_prefix} Vertex 429 ResourceExhausted (retry exhausted) — fallback: {e}")  # V143 #3
                last_error = "timeout"
            else:
                logger.warning(f"{log_prefix} Vertex ClientError {getattr(e, 'code', '?')}: {e}")
                last_error = "error"
            _breaker._record_failure()
            break
        except asyncio.TimeoutError:
            logger.warning(f"{log_prefix} Timeout Gemini Vertex ({timeout_gemini}s) — fallback")
            _breaker._record_failure()
            last_error = "timeout"
            break
        except genai_errors.ServerError as e:
            logger.warning(f"{log_prefix} Vertex ServerError {getattr(e, 'code', '?')}: {e}")
            _breaker._record_failure()
            last_error = "error"
            break
        except genai_errors.APIError as e:
            logger.error(f"{log_prefix} Vertex APIError SDK: {type(e).__name__}: {e}")
            _breaker._record_failure()
            last_error = "error"
            break
        except Exception as e:
            logger.error(f"{log_prefix} Exception inattendue Vertex: {type(e).__name__}: {e}")
            last_error = "error"
            break

    # Si pas de response (exception ou cap retry) → fallback mapping
    if response_vertex is None:
        _track_error(_retry_start, call_type, lang)  # 1.6.067 — 1 ligne par demande, 0 token
        if last_error == "timeout":
            return {"success": False, "data": None, "error": "Timeout Gemini", "status_code": 503}
        return {"success": False, "data": None, "error": "Erreur interne du serveur", "status_code": 500}

    _track_usage(_retry_start, response_vertex, call_type, lang)  # 1.6.067 — durée relances comprises

    # Parse réponse SDK B
    try:
        text = (response_vertex.text or "").strip()
    except (ValueError, AttributeError):
        logger.warning(f"{log_prefix} Vertex response blocked (SAFETY/RECITATION)")
        return {"success": False, "data": None, "error": "Gemini: réponse bloquée", "status_code": 502}

    if not text:
        return {"success": False, "data": None, "error": "Gemini: réponse vide", "status_code": 502}

    pitchs, error = parse_pitch_json(text)
    if error:
        logger.warning(f"{log_prefix} JSON invalide: {text[:200]}")
        return error

    logger.info(f"{log_prefix} OK — {len(pitchs)} pitchs générés")
    result = {"success": True, "data": {"pitchs": pitchs}, "error": None, "status_code": 200}
    # V127 — cache succès (grilles_data + lang + prompt_name pour 24h)
    pitch_cache.set(grilles_data, lang, prompt_name, result)
    return result
