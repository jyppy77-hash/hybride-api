"""
Text-to-SQL — EuroMillions thin wrapper.
Shared validation/cleaning/execution/formatting in base_chat_sql.py.
EM-specific: prochain tirage EM, tirage data EM, SQL generation (prompt EM, table tirages_euromillions).

V131.D — Migration AI Studio httpx → google-genai SDK (Vertex AI).
ADC auth, modèle gemini-2.5-flash région europe-west1. Pattern V131.A
identique à enrich_analysis_base / call_gemini_and_respond / handle_pitch_common.
"""

import asyncio
import logging
import time
from datetime import date, timedelta

import aiomysql

from google.genai import errors as genai_errors, types

import db_cloudsql
from services.prompt_loader import load_prompt_em
from services.circuit_breaker import gemini_breaker_sql, CircuitOpenError
from services.base_chat_sql import (
    _JOURS_FR, _clean_gemini_sql, _build_gemini_sql_contents, _guard_non_sql,
    generate_sql_with_429_retry, SqlRetryCircuitOpen,  # 1.6.078 — relance 429 (D4)
)
from services.gemini_shared import (
    _get_client, _is_rate_limit_error,
    _track_error, _track_usage,  # 1.6.067 — traçage gemini_tracking (sql_em)
    _VERTEX_MODEL_NAME, _V131_E_SAFETY_SETTINGS_RELAX,
)

# Re-export shared functions (consumers import from here)
from services.base_chat_sql import (  # noqa: F401
    _validate_sql, _ensure_limit, _execute_safe_sql, _format_sql_result,
    _MAX_SQL_PER_SESSION, _MAX_SQL_INPUT_LENGTH, _SQL_FORBIDDEN,
    _SQL_LIMIT_MESSAGES, ALLOWED_TABLES_LOTO, ALLOWED_TABLES_EM,
)

logger = logging.getLogger(__name__)

# Jours de tirage EuroMillions : mardi (1), vendredi (4)
_JOURS_TIRAGE_EM = [1, 4]


async def _get_prochain_tirage_em() -> str | None:
    """
    Calcule la date du prochain tirage EuroMillions (mardi, vendredi).
    Returns: contexte formate ou None si erreur.
    """
    try:
        today = date.today()

        next_draw = None
        for delta in range(7):
            candidate = today + timedelta(days=delta)
            if candidate.weekday() in _JOURS_TIRAGE_EM:
                next_draw = candidate
                break

        jour_fr = _JOURS_FR[next_draw.weekday()]
        date_str = next_draw.strftime("%d/%m/%Y")

        if next_draw == today:
            quand = "ce soir"
        elif next_draw == today + timedelta(days=1):
            quand = "demain soir"
        else:
            quand = f"{jour_fr} prochain"

        # Dernier tirage en BDD
        try:
            async with db_cloudsql.get_connection_readonly() as conn:
                cursor = await conn.cursor()
                await cursor.execute("SELECT MAX(date_de_tirage) as last FROM tirages_euromillions")
                row = await cursor.fetchone()
                last_draw = str(row['last']) if row and row['last'] else None
        except (aiomysql.Error, asyncio.TimeoutError, ConnectionError, OSError) as e:
            logger.error("[EM CHAT] DB error prochain tirage (%s): %s", type(e).__name__, e)
            last_draw = None
        except Exception as e:
            logger.exception("[EM CHAT] Unexpected error prochain tirage: %s", e)
            last_draw = None

        lines = ["[PROCHAIN TIRAGE]"]
        lines.append(f"Date du prochain tirage : {jour_fr} {date_str} ({quand})")
        lines.append("Jours de tirage EuroMillions : mardi et vendredi")
        if last_draw:
            lines.append(
                "Date du dernier tirage enregistré (tirage le plus récent, tous numéros confondus — "
                f"ce n'est PAS la dernière sortie d'un numéro) : {last_draw}"
            )

        return "\n".join(lines)
    except (aiomysql.Error, asyncio.TimeoutError, ConnectionError, OSError) as e:
        logger.error("[EM CHAT] Prochain tirage error (%s): %s", type(e).__name__, e)
        return None
    except Exception as e:
        logger.exception("[EM CHAT] Unexpected prochain tirage error: %s", e)
        return None


async def _get_tirage_data_em(target) -> dict | None:
    """
    Recupere un tirage EuroMillions depuis la DB.
    target: "latest" ou un objet date.
    Retourne dict {date, boules, etoiles} ou None.
    """
    async with db_cloudsql.get_connection_readonly() as conn:
      try:
        cursor = await conn.cursor()
        if target == "latest":
            await cursor.execute("""
                SELECT date_de_tirage, boule_1, boule_2, boule_3, boule_4, boule_5,
                       etoile_1, etoile_2
                FROM tirages_euromillions ORDER BY date_de_tirage DESC LIMIT 1
            """)
        else:
            await cursor.execute("""
                SELECT date_de_tirage, boule_1, boule_2, boule_3, boule_4, boule_5,
                       etoile_1, etoile_2
                FROM tirages_euromillions WHERE date_de_tirage = %s
                LIMIT 1
            """, (target,))

        row = await cursor.fetchone()
        if row:
            return {
                "date": row["date_de_tirage"],
                "boules": [row["boule_1"], row["boule_2"], row["boule_3"],
                           row["boule_4"], row["boule_5"]],
                "etoiles": [row["etoile_1"], row["etoile_2"]],
            }
        return None
      except (aiomysql.Error, asyncio.TimeoutError, ConnectionError, OSError) as e:
        logger.error("[EM CHAT] _get_tirage_data_em error (%s): %s", type(e).__name__, e)
        return None
      except Exception as e:
        logger.exception("[EM CHAT] Unexpected _get_tirage_data_em error: %s", e)
        return None


async def _generate_sql_em(question: str, client, api_key: str, history: list = None, lang: str = "fr", *,
                           started_at: float | None = None, failure_box: dict | None = None) -> str | None:
    """Appelle Gemini Vertex AI pour convertir une question EM en SQL (avec contexte conversationnel).

    V131.D — Migration AI Studio httpx → google-genai SDK (Vertex AI). ADC auth.
    Les paramètres `client` et `api_key` sont conservés pour rétrocompat
    signature (appelant `chat_pipeline_shared.py:432` via
    `generate_sql_fn(sql_input, http_client, gem_api_key, **kwargs)`)
    mais IGNORÉS côté implémentation.
    1.6.078 — une relance sur 429 (generate_sql_with_429_retry) ; `started_at` = instant du
    wait_for externe ; `failure_box["cause"] = "SqlVertex429"` si l'échec final est un 429.
    """
    _ = client, api_key  # noqa: F841  # V131.D DEPRECATED — paramètres ignorés

    today_str = date.today().strftime("%Y-%m-%d")
    sql_prompt = load_prompt_em("prompt_sql_generator_em", lang=lang)
    if not sql_prompt:
        return None
    sql_prompt = sql_prompt.replace("{TODAY}", today_str)

    sql_contents = _build_gemini_sql_contents(question, history)

    # V131.D — breaker state check avant appel (ex-`gemini_breaker_sql.call`
    # qui wrappait httpx.post). Pattern V131.A enrich_analysis_base.
    if gemini_breaker_sql.state == gemini_breaker_sql.OPEN:
        logger.warning("[EM TEXT-TO-SQL] Circuit breaker ouvert — fallback")
        return None

    config = types.GenerateContentConfig(
        system_instruction=sql_prompt,
        temperature=0.0,
        max_output_tokens=300,
        # V131.E — safety_settings BLOCK_ONLY_HIGH (réduit faux positifs SAFETY)
        safety_settings=_V131_E_SAFETY_SETTINGS_RELAX,
        # V131.E — thinking_budget=0 désactive le raisonnement interne gemini-2.5-flash
        # (déterministe T=0, pas de raisonnement utile pour génération SQL)
        thinking_config=types.ThinkingConfig(thinking_budget=0),
    )

    _t0 = time.monotonic()  # 1.6.067 — gemini_tracking
    try:
        vertex_client = _get_client()
        response = await generate_sql_with_429_retry(  # 1.6.078 — 1 relance 429 (D4), 8 s par tentative
            lambda: vertex_client.aio.models.generate_content(
                model=_VERTEX_MODEL_NAME,
                contents=sql_contents,
                config=config,
            ),
            breaker=gemini_breaker_sql, log_prefix="[EM TEXT-TO-SQL]", started_at=started_at,
        )
    except CircuitOpenError:
        # Race : state flipped entre check et appel — fallback
        return None
    except SqlRetryCircuitOpen as e:
        # 1.6.078 — disjoncteur OPEN avant la relance : pas d'échec en plus, mais la requête a échoué sur 429
        logger.warning("[EM TEXT-TO-SQL] Circuit breaker ouvert avant la relance 429 — fallback: %s", e.error)
        if failure_box is not None:
            failure_box["cause"] = "SqlVertex429"
        _track_error(_t0, "sql_em", lang)
        return None
    except asyncio.TimeoutError as e:
        logger.warning("[EM TEXT-TO-SQL] Timeout Gemini Vertex (%.1fs) — fallback",  # 1.6.078 : délai réel
                       getattr(e, "sql_attempt_timeout", 8.0))
        gemini_breaker_sql._record_failure()
        _track_error(_t0, "sql_em", lang)
        return None
    except genai_errors.ClientError as e:
        if _is_rate_limit_error(e):
            logger.warning("[EM TEXT-TO-SQL] Vertex 429 ResourceExhausted — fallback: %s", e)  # V143 #3
            if failure_box is not None:
                failure_box["cause"] = "SqlVertex429"  # 1.6.078 (D6) — échec final sur 429
        else:
            logger.warning("[EM TEXT-TO-SQL] Vertex ClientError %s: %s", getattr(e, 'code', '?'), e)
        gemini_breaker_sql._record_failure()
        _track_error(_t0, "sql_em", lang)
        return None
    except genai_errors.ServerError as e:
        logger.warning("[EM TEXT-TO-SQL] Vertex ServerError %s: %s", getattr(e, 'code', '?'), e)
        gemini_breaker_sql._record_failure()
        _track_error(_t0, "sql_em", lang)
        return None
    except genai_errors.APIError as e:
        logger.error("[EM TEXT-TO-SQL] Vertex APIError SDK: %s: %s", type(e).__name__, e)
        gemini_breaker_sql._record_failure()
        _track_error(_t0, "sql_em", lang)
        return None
    except Exception as e:
        logger.exception("[EM TEXT-TO-SQL] Unexpected SQL generation error: %s", e)
        _track_error(_t0, "sql_em", lang)
        return None

    _track_usage(_t0, response, "sql_em", lang)  # 1.6.067

    # Parse réponse SDK B
    try:
        raw = (response.text or "").strip()
    except (ValueError, AttributeError):
        # SAFETY/RECITATION block : .text lève ValueError — pas de _record_success
        logger.warning("[EM TEXT-TO-SQL] Vertex response blocked (SAFETY/RECITATION)")
        return None

    # V131.A FIX — record_success dès que round-trip OK (indépendant contenu)
    gemini_breaker_sql._record_success()

    text = _clean_gemini_sql(raw)
    # 1.6.085 (PC-5) — cause NO_SQL converti / REJECTED posée dans failure_box
    return _guard_non_sql(text, "EM TEXT-TO-SQL", failure_box, ALLOWED_TABLES_EM)
