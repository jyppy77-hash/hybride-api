"""
Base Text-to-SQL — shared validation, constants, cleaning, execution, formatting.
Game-specific SQL generation, DB queries, and prompts stay in wrappers.
"""

import asyncio
import random
import re
import logging
import time

import aiomysql
from google.genai import errors as genai_errors

import db_cloudsql
from db_cloudsql import ReadonlyPoolUnavailable
from services.base_chat_utils import _format_date_fr
from services.gemini_shared import _is_rate_limit_error

logger = logging.getLogger(__name__)


# ────────────────────────────────────────────
# Lot 1.6.078 (D4) — relance 429 de la génération SQL (Loto + EM)
# ────────────────────────────────────────────
# Une seule relance, sur 429 seulement, DANS le plafond existant de la génération
# (_TIMEOUTS["sql_generate"] = 10 s, chat_pipeline_shared.py — non importable ici : import
# circulaire ; égalité épinglée par tests/test_lot_1_6_078.py). Pattern V129.1 / V143 :
# relance silencieuse, disjoncteur vérifié avant la relance, un seul _record_failure à l'échec
# final (fait par l'appelant, dans ses handlers existants).
_SQL_GENERATE_BUDGET = 10.0       # = _TIMEOUTS["sql_generate"], inchangé
_SQL_MAX_RETRIES_429 = 1
_SQL_RETRY_BACKOFF_BASE = 2.0     # attente = 2 s + U(0, 1 s)
_SQL_RETRY_JITTER_MAX = 1.0
_SQL_RETRY_MIN_REMAINING = 3.0    # pas de relance si le temps restant est < 3 s
_SQL_ATTEMPT_MARGIN = 0.5         # 2e tentative : min(8 s, restant − 0,5 s)
_SQL_ATTEMPT_MAX = 8.0            # délai d'une tentative (1re tentative : 8 s, comme avant)


class SqlRetryCircuitOpen(Exception):
    """Disjoncteur OPEN constaté juste avant la relance, après un 1er 429 (porte ce 429)."""

    def __init__(self, error: Exception):
        super().__init__(str(error))
        self.error = error


def _sql_clock() -> float:
    """Horloge de la relance (fonction dédiée : figée par les tests sans toucher asyncio)."""
    return time.monotonic()


async def generate_sql_with_429_retry(call, *, breaker, log_prefix: str, started_at: float | None = None):
    """Appel Vertex de la génération SQL avec au plus UNE relance sur 429.

    `call()` renvoie la coroutine Vertex (une nouvelle par tentative). `started_at` : instant
    du `wait_for` externe de run_text_to_sql (pris par l'appelant) ; à défaut, l'entrée ici.
    Renvoie la réponse, ou lève l'erreur finale, traitée par les handlers existants de
    l'appelant (un seul _record_failure / _track_error). Cas particulier : disjoncteur OPEN
    constaté avant la relance → SqlRetryCircuitOpen (aucun appel, aucun échec en plus).
    Une annulation (CancelledError du wait_for externe) n'est jamais interceptée.
    """
    start = _sql_clock() if started_at is None else started_at
    attempt = 0
    timeout = _SQL_ATTEMPT_MAX
    while True:
        try:
            return await asyncio.wait_for(call(), timeout=timeout)
        except asyncio.TimeoutError as e:
            e.sql_attempt_timeout = timeout  # délai réel de la tentative expirée (libellé du handler)
            raise
        except genai_errors.ClientError as e:
            if not _is_rate_limit_error(e) or attempt >= _SQL_MAX_RETRIES_429:
                raise
            remaining = _SQL_GENERATE_BUDGET - (_sql_clock() - start)
            if remaining < _SQL_RETRY_MIN_REMAINING:
                logger.warning("%s [V129_1_RETRY] 429, no budget left (%.1fs) — no retry",
                               log_prefix, remaining)
                raise
            backoff = _SQL_RETRY_BACKOFF_BASE * (2 ** attempt) + random.uniform(0, _SQL_RETRY_JITTER_MAX)
            attempt += 1
            logger.warning("%s [V129_1_RETRY] attempt=%d/%d 429, backoff=%.1fs",
                           log_prefix, attempt, _SQL_MAX_RETRIES_429, backoff)
            await asyncio.sleep(backoff)
            if breaker.state == breaker.OPEN:
                raise SqlRetryCircuitOpen(e) from e
            timeout = min(_SQL_ATTEMPT_MAX, _SQL_GENERATE_BUDGET - (_sql_clock() - start) - _SQL_ATTEMPT_MARGIN)
            if timeout <= 0:
                logger.warning("%s [V129_1_RETRY] no time left after backoff — no attempt", log_prefix)
                raise e  # échec final sur 429 (handler 429 de l'appelant)


# ────────────────────────────────────────────
# Constants
# ────────────────────────────────────────────

_MAX_SQL_PER_SESSION = 10
_MAX_SQL_INPUT_LENGTH = 500

# F01 V83: i18n messages when SQL session limit is reached
_SQL_LIMIT_MESSAGES = {
    "fr": "Vous avez atteint la limite de requêtes pour cette session. Rechargez la page pour continuer.",
    "en": "You have reached the query limit for this session. Reload the page to continue.",
    "es": "Ha alcanzado el límite de consultas para esta sesión. Recargue la página para continuar.",
    "pt": "Você atingiu o limite de consultas para esta sessão. Recarregue a página para continuar.",
    "de": "Sie haben das Abfragelimit für diese Sitzung erreicht. Laden Sie die Seite neu, um fortzufahren.",
    "nl": "U heeft de limiet voor zoekopdrachten in deze sessie bereikt. Herlaad de pagina om verder te gaan.",
}

_SQL_FORBIDDEN = [
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "TRUNCATE",
    "REPLACE INTO", "GRANT", "REVOKE", "EXEC ", "EXECUTE", "CALL ",
    "SLEEP", "BENCHMARK", "LOAD_FILE", "INTO OUTFILE", "INTO DUMPFILE",
    "INFORMATION_SCHEMA", "MYSQL.", "PERFORMANCE_SCHEMA", "SYS.",
]

# 1.6.055: SQL genere refuse quand le pool lecture seule est indisponible (6 langues).
# Consigne interne en FR (code-matched), message transmis dans la langue de l'utilisateur.
_SQL_UNAVAILABLE_GUARD = (
    "[RÉSULTAT SQL]\nDonnées momentanément indisponibles : ne cite AUCUN chiffre, "
    "date ni numéro. Transmets ce message : "
)
_SQL_UNAVAILABLE_MESSAGES = {
    "fr": "Les statistiques détaillées sont momentanément indisponibles. Réessaie dans quelques minutes.",
    "en": "Detailed statistics are temporarily unavailable. Please try again in a few minutes.",
    "es": "Las estadísticas detalladas no están disponibles en este momento. "
          "Vuelve a intentarlo en unos minutos.",
    "pt": "As estatísticas detalhadas estão temporariamente indisponíveis. "
          "Tenta novamente daqui a alguns minutos.",
    "de": "Die detaillierten Statistiken sind vorübergehend nicht verfügbar. "
          "Versuche es in ein paar Minuten erneut.",
    "nl": "De gedetailleerde statistieken zijn tijdelijk niet beschikbaar. "
          "Probeer het over een paar minuten opnieuw.",
}

# 1.6.085 (PC-4, Q1 option a) — garde après NO_SQL / REJECTED : aucune donnée calculée. Balise longue
# « [RÉSULTAT SQL — … ] » d'un seul tenant (retirée par _INTERNAL_TAGS_PATTERNS si elle fuit ; jamais
# comptée par le plafond de session, qui cherche « [RÉSULTAT SQL] »). Limitée aux statistiques.
_SQL_NODATA_GUARD_PREFIX = "[RÉSULTAT SQL — "
_SQL_NODATA_GUARDS = {
    "fr": _SQL_NODATA_GUARD_PREFIX + "aucune donnée calculée pour cette question : ne cite aucune fréquence, "
          "aucun écart, aucune date ni aucun numéro de tirage qui ne figure pas dans un bloc de données. "
          "Les réponses générales sur le site ou le moteur restent possibles.]",
    "en": _SQL_NODATA_GUARD_PREFIX + "no data was computed for this question: do not cite any frequency, "
          "gap, date or draw number that does not appear in a data block. "
          "General answers about the site or the engine remain possible.]",
    "es": _SQL_NODATA_GUARD_PREFIX + "no se ha calculado ningún dato para esta pregunta: no cites ninguna "
          "frecuencia, ningún intervalo, ninguna fecha ni ningún número de sorteo que no figure en un bloque "
          "de datos. Las respuestas generales sobre el sitio o el motor siguen siendo posibles.]",
    "pt": _SQL_NODATA_GUARD_PREFIX + "nenhum dado foi calculado para esta pergunta: não cites nenhuma "
          "frequência, nenhum intervalo, nenhuma data nem nenhum número de sorteio que não figure num bloco "
          "de dados. As respostas gerais sobre o site ou o motor continuam possíveis.]",
    "de": _SQL_NODATA_GUARD_PREFIX + "für diese Frage wurden keine Daten berechnet: nenne keine Häufigkeit, "
          "keinen Abstand, kein Datum und keine Ziehungszahl, die nicht in einem Datenblock steht. "
          "Allgemeine Antworten zur Website oder zum Motor bleiben möglich.]",
    "nl": _SQL_NODATA_GUARD_PREFIX + "voor deze vraag zijn geen gegevens berekend: noem geen frequentie, "
          "geen tussenpoos, geen datum en geen trekkingsnummer dat niet in een gegevensblok staat. "
          "Algemene antwoorden over de site of de motor blijven mogelijk.]",
}

# F01 V82: Whitelist tables autorisees par game (defense semantique Gemini)
ALLOWED_TABLES_LOTO = frozenset({"tirages"})
ALLOWED_TABLES_EM = frozenset({"tirages_euromillions"})

# 1.6.055: extraction complete des tables (virgules, JOIN, alias, parentheses), fail-closed.
# Remplace _TABLE_RE (S13 V94) qui ne lisait que le 1er nom apres FROM/JOIN.
_STRING_LIT_RE = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")
_SCHEMA_REF_RE = re.compile(
    r"\b(?:information_schema|mysql|performance_schema|sys|lotofrance|lotofrance_staging)\s*`?\s*\.",
    re.IGNORECASE,
)
# MySQL 8 : `TABLE t` lit une table sans FROM (ex. ... UNION ALL TABLE chat_log)
_TABLE_STMT_RE = re.compile(r"\bTABLE\b", re.IGNORECASE)
_FROM_RE = re.compile(r"\bFROM\b", re.IGNORECASE)
_FROM_END_RE = re.compile(
    r"\b(?:WHERE|GROUP\s+BY|ORDER\s+BY|HAVING|LIMIT|UNION|WINDOW|FOR|LOCK|INTO)\b", re.IGNORECASE,
)
_JOIN_RE = re.compile(
    r"\b(?:NATURAL\s+|CROSS\s+|INNER\s+|STRAIGHT_|(?:LEFT|RIGHT)\s+(?:OUTER\s+)?)?JOIN\b", re.IGNORECASE,
)
_JOIN_COND_RE = re.compile(r"\b(?:ON|USING)\b", re.IGNORECASE)
_TABLE_ITEM_RE = re.compile(r"^`?(\w+)`?(?:\s+(?:AS\s+)?`?\w+`?)?$", re.IGNORECASE)
# Fonctions dont la syntaxe contient FROM sans lire de table : EXTRACT(YEAR FROM d), TRIM(x FROM y)...
_FROM_FUNCS = frozenset({"EXTRACT", "TRIM", "SUBSTRING", "SUBSTR", "POSITION"})
_SELECT_START_RE = re.compile(r"[\s(]*SELECT\b", re.IGNORECASE)  # via .match() : ancre a la position


def _depths(s: str) -> list[int]:
    """Profondeur de parentheses AVANT chaque caractere de s."""
    out, depth = [], 0
    for ch in s:
        out.append(depth)
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
    return out


def _read_from_clause(s: str, start: int) -> str:
    """Clause FROM : de start jusqu'a un mot-cle de fin (niveau 0) ou la ')' qui ferme le bloc."""
    depth = 0
    i = start
    while i < len(s):
        ch = s[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and (i == 0 or not (s[i - 1].isalnum() or s[i - 1] == "_")) and _FROM_END_RE.match(s, i):
            break
        i += 1
    return s[start:i]


def _split_top_level(clause: str) -> list[str]:
    """Decoupe la clause FROM sur virgules et JOIN de niveau 0, coupe les conditions ON/USING."""
    depth = _depths(clause)
    cuts = [(m.start(), m.end()) for m in re.finditer(r",", clause) if depth[m.start()] == 0]
    cuts += [(m.start(), m.end()) for m in _JOIN_RE.finditer(clause) if depth[m.start()] == 0]
    items, pos = [], 0
    for a, b in sorted(cuts):
        items.append(clause[pos:a])
        pos = b
    items.append(clause[pos:])
    out = []
    for item in items:
        d = _depths(item)
        cond = next((m.start() for m in _JOIN_COND_RE.finditer(item) if d[m.start()] == 0), None)
        out.append(item[:cond] if cond is not None else item)
    return out


def _from_context(s: str, pos: int) -> str:
    """Nature du FROM en position pos : 'table' (niveau 0 ou sous-requete), 'func' (EXTRACT...), 'unknown'."""
    stack = []
    for i in range(pos):
        if s[i] == "(":
            stack.append(i)
        elif s[i] == ")" and stack:
            stack.pop()
    if not stack:
        return "table"
    opener = stack[-1]
    if _SELECT_START_RE.match(s, opener + 1):
        return "table"
    m = re.search(r"(\w+)\s*$", s[:opener])
    if m and m.group(1).upper() in _FROM_FUNCS:
        return "func"
    return "unknown"


def _extract_tables(sql: str) -> list[str] | None:
    """1.6.055 — Toutes les tables apres FROM / JOIN / virgule. None = forme non reconnue → rejet."""
    s = _STRING_LIT_RE.sub("''", sql)
    tables = []
    for m in _FROM_RE.finditer(s):
        ctx = _from_context(s, m.start())
        if ctx == "func":
            continue
        if ctx == "unknown":
            return None                              # FROM dans une parenthese non reconnue → rejet
        for item in _split_top_level(_read_from_clause(s, m.end())):
            item = item.strip()
            if item.startswith("("):
                if _SELECT_START_RE.match(item):
                    continue                         # sous-requete / table derivee : son FROM est lu par la boucle
                return None                          # (table) entre parentheses → rejet
            mt = _TABLE_ITEM_RE.match(item)
            if not mt:
                return None                          # schema.table, fonction, index hint, vide... → rejet
            tables.append(mt.group(1))
    return tables

# F04: single source of truth for French weekday names (shared Loto + EM)
_JOURS_FR = {
    0: "lundi", 1: "mardi", 2: "mercredi", 3: "jeudi",
    4: "vendredi", 5: "samedi", 6: "dimanche",
}


# ────────────────────────────────────────────
# Validation (pure functions — no DB dependency)
# ────────────────────────────────────────────

def _validate_sql(sql: str, *, allowed_tables: frozenset[str]) -> bool:
    """Valide la securite du SQL genere (SELECT only, pas de mots interdits).

    Args:
        sql: SQL string to validate.
        allowed_tables: only these table names are permitted after FROM/JOIN (required).
    1.6.085 : delegue a _validate_sql_reason (None = valide) ; booleen et appelants inchanges.
    """
    return _validate_sql_reason(sql, allowed_tables=allowed_tables) is None


# 1.6.085 (PC-1) — ORDER BY / LIMIT de niveau 0 places avant un UNION de niveau 0 (forme de la 1064)
_UNION_KW_RE = re.compile(r"\bUNION\b", re.IGNORECASE)
_ORDER_LIMIT_KW_RE = re.compile(r"\b(?:ORDER\s+BY|LIMIT)\b", re.IGNORECASE)


def _paren_balanced(s: str) -> bool:
    """1.6.085 (PC-6 partiel) — parentheses equilibrees (s sans litteraux) : jamais < 0, 0 a la fin."""
    depth = 0
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _validate_sql_reason(sql: str, *, allowed_tables: frozenset[str]) -> str | None:
    """1.6.085 (PC-5) — None si le SQL est valide, sinon la cause du rejet (error_detail de REJECTED) :
    SqlRejectedLength, SqlRejectedMultiline, SqlRejectedForbidden (;, commentaires, mots interdits, UNION nu),
    SqlRejectedParen, SqlRejectedUnionOrder, SqlRejectedTable, SqlRejectedOther (tete, nombre de SELECT).
    """
    if not sql:
        return "SqlRejectedLength"
    if len(sql) > 1000:
        return "SqlRejectedLength"

    # F03 V82: guard multi-statement par newline (defense-in-depth)
    lines = [ln.strip() for ln in sql.strip().splitlines() if ln.strip()]
    if len(lines) > 1:
        joined = " ".join(lines)
        if not re.search(r"\bUNION\s+ALL\b", joined, re.IGNORECASE):
            logger.warning("[TEXT2SQL] Multi-statement SQL detected (newline): %s", sql[:200])
            return "SqlRejectedMultiline"
        sql = joined  # normalise en une seule ligne pour la suite

    upper = sql.strip().upper()
    # 1.6.085 (PC-1, D4) — tete SELECT, eventuellement precedee de parentheses ouvrantes ; WITH refuse
    if not _SELECT_START_RE.match(upper):
        return "SqlRejectedOther"
    if ";" in sql:
        return "SqlRejectedForbidden"
    if "--" in sql or "/*" in sql:
        return "SqlRejectedForbidden"
    # F01 V84: MySQL-style # comment (defense-in-depth — mitigated by readonly pool)
    if "#" in sql:
        logger.warning("[TEXT2SQL] SQL comment # detected: %s", sql[:200])
        return "SqlRejectedForbidden"
    for kw in _SQL_FORBIDDEN:
        if kw in upper:
            return "SqlRejectedForbidden"
    # UNION ALL is legitimate (frequency counting via unpivot).
    # Bare UNION (without ALL) is blocked as potential injection vector.
    if "UNION" in upper and "UNION ALL" not in upper:
        return "SqlRejectedForbidden"
    # Defense-in-depth: block deeply nested subqueries.
    # UNION ALL unpivot legitimately uses up to 8 SELECTs (1 outer + 5 boules + 2 etoiles).
    # Threshold at 10 blocks pathological nesting while allowing all valid patterns.
    if upper.count("SELECT") > 10:
        return "SqlRejectedOther"

    no_literals = _STRING_LIT_RE.sub("''", sql)
    # 1.6.085 (PC-6 partiel) — parentheses desequilibrees (SQL tronque) : REJECTED au lieu d'une 1064
    if not _paren_balanced(no_literals):
        logger.warning("[TEXT2SQL] Unbalanced parentheses: %s", sql[:200])
        return "SqlRejectedParen"
    # 1.6.085 (PC-1) — ORDER BY / LIMIT de niveau 0 avant un UNION de niveau 0 : forme de la 1064
    depth = _depths(no_literals)
    top_unions = [m.start() for m in _UNION_KW_RE.finditer(no_literals) if depth[m.start()] == 0]
    if top_unions and any(depth[m.start()] == 0 and m.start() < top_unions[-1]
                          for m in _ORDER_LIMIT_KW_RE.finditer(no_literals)):
        logger.warning("[TEXT2SQL] ORDER BY/LIMIT before top-level UNION: %s", sql[:200])
        return "SqlRejectedUnionOrder"

    # F01 V82: whitelist tables — reject if SQL references unauthorized tables
    # 1.6.055: toutes les tables (virgules, JOIN, sous-requetes), fail-closed
    if _SCHEMA_REF_RE.search(no_literals):
        logger.warning("[TEXT2SQL] Schema-qualified reference: %s", sql[:200])
        return "SqlRejectedTable"
    if _TABLE_STMT_RE.search(no_literals):
        logger.warning("[TEXT2SQL] TABLE statement rejected: %s", sql[:200])
        return "SqlRejectedTable"
    tables_found = _extract_tables(sql)
    if tables_found is None:
        logger.warning("[TEXT2SQL] Unparseable FROM clause: %s", sql[:200])
        return "SqlRejectedTable"
    if not tables_found:
        logger.warning("[TEXT2SQL] No FROM clause found in SQL: %s", sql[:200])
        return "SqlRejectedTable"
    for tbl in tables_found:
        if tbl.lower() not in {t.lower() for t in allowed_tables}:
            logger.warning("[TEXT2SQL] Unauthorized table '%s' in SQL: %s", tbl, sql[:200])
            return "SqlRejectedTable"

    return None


# S03 V94: regex to extract and cap existing LIMIT value
_LIMIT_RE = re.compile(
    r"\bLIMIT\s+(\d+)\s*(?:,\s*(\d+))?(?:\s+OFFSET\s+\d+)?",
    re.IGNORECASE,
)


def _ensure_limit(sql: str, max_limit: int = 20) -> str:
    """Ajoute LIMIT si absent, plafonne a max_limit si present.

    1.6.085 (PC-3) — seul le LIMIT de profondeur 0 (hors litteraux) compte : les sous-requetes
    ne sont jamais modifiees ; sans LIMIT de niveau 0, « LIMIT max_limit » est ajoute en fin. Idempotent.
    """
    # litteraux masques a longueur egale : les positions restent celles de sql
    masked = _STRING_LIT_RE.sub(lambda lit: "_" * len(lit.group(0)), sql)
    depth = _depths(masked)
    m = next((x for x in _LIMIT_RE.finditer(masked) if depth[x.start()] == 0), None)
    if not m:
        return sql.rstrip() + f" LIMIT {max_limit}"
    # LIMIT offset, count (MySQL syntax) → cap count (group 2)
    if m.group(2) is not None:
        count = int(m.group(2))
        if count > max_limit:
            return sql[:m.start(2)] + str(max_limit) + sql[m.end(2):]
    else:
        # LIMIT N  or  LIMIT N OFFSET M → cap N
        count = int(m.group(1))
        if count > max_limit:
            return sql[:m.start(1)] + str(max_limit) + sql[m.end(1):]
    return sql


# ────────────────────────────────────────────
# SQL cleaning — F14: deduplicated from chat_sql + chat_sql_em
# ────────────────────────────────────────────

def _clean_gemini_sql(raw: str) -> str:
    """Nettoie le SQL brut retourne par Gemini (backticks, markdown, prefix 'sql')."""
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()
    if text.upper().startswith("SQL"):
        text = text[3:].strip()
        if text.startswith("\n"):
            text = text[1:]
    return text.strip()


# ────────────────────────────────────────────
# Gemini contents builder (shared Loto + EM)
# ────────────────────────────────────────────

def _build_gemini_sql_contents(question: str, history: list = None) -> list:
    """Construit les contents Gemini avec historique pour resolution de contexte."""
    sql_contents = []
    if history:
        for msg in history[-6:]:
            role = "user" if msg.role == "user" else "model"
            # Fusionner les messages consecutifs de meme role (requis par Gemini)
            if sql_contents and sql_contents[-1]["role"] == role:
                sql_contents[-1]["parts"][0]["text"] += "\n" + msg.content
            else:
                sql_contents.append({"role": role, "parts": [{"text": msg.content}]})
    # Gemini exige que contents commence par "user"
    while sql_contents and sql_contents[0]["role"] == "model":
        sql_contents.pop(0)

    sql_contents.append({"role": "user", "parts": [{"text": question}]})
    return sql_contents


# ────────────────────────────────────────────
# Gemini call for SQL generation (shared Loto + EM)
# ────────────────────────────────────────────

def _guard_non_sql(text: str, log_prefix: str, failure_box: dict | None = None,
                   allowed_tables: frozenset[str] | None = None) -> str | None:
    """Reject if Gemini returned natural language instead of SQL. Returns cleaned text or 'NO_SQL'.

    1.6.085 (PC-1, D4) — tete SELECT eventuellement precedee de parentheses ouvrantes ; WITH → NO_SQL.
    1.6.085 (PC-5) — failure_box : "SqlNoSqlCoerced" si la sortie est convertie (un NO_SQL rendu tel quel
    n'a pas de cause) ; avec allowed_tables, "reject_cause" = cause de rejet du validateur (REJECTED).
    """
    if text and text.upper() != "NO_SQL" and not _SELECT_START_RE.match(text):
        logger.warning("[%s] Non-SQL output rejected: %s", log_prefix, text[:100])
        if failure_box is not None:
            failure_box.setdefault("cause", "SqlNoSqlCoerced")
        return "NO_SQL"
    if text and text.upper() != "NO_SQL" and failure_box is not None and allowed_tables is not None:
        reason = _validate_sql_reason(text, allowed_tables=allowed_tables)
        if reason:
            failure_box["reject_cause"] = reason
    return text


# ────────────────────────────────────────────
# Execution + formatting (shared Loto + EM)
# ────────────────────────────────────────────

async def _execute_safe_sql(sql: str, *, allowed_tables: frozenset[str]) -> list | None:
    """Execute le SQL valide avec connexion DB readonly. Defense-in-depth: re-validates + ensure LIMIT."""
    if not _validate_sql(sql, allowed_tables=allowed_tables):
        logger.warning("[TEXT2SQL] _execute_safe_sql rejected unvalidated SQL: %s", sql[:100])
        return None
    sql = _ensure_limit(sql)  # F02 V74: defense-in-depth — cap LIMIT even if caller forgot
    try:
        # 1.6.055: pool lecture seule strict, jamais de repli sur le pool principal
        async with db_cloudsql.get_connection_chatbot_sql() as conn:
            cursor = await conn.cursor()
            await cursor.execute(sql)
            rows = await cursor.fetchall()
            return rows
    except ReadonlyPoolUnavailable:
        raise  # remonte a run_text_to_sql (reponse propre 6 langues)
    except (aiomysql.Error, asyncio.TimeoutError, ConnectionError, OSError) as e:
        logger.error("[TEXT-TO-SQL] SQL execution error (%s): %s", type(e).__name__, e)
        return None
    except Exception as e:
        logger.exception("[TEXT-TO-SQL] Unexpected SQL execution error: %s", e)
        return None


def _format_sql_result(rows: list) -> str:
    """Formate les resultats SQL en bloc de contexte pour Gemini."""
    if not rows:
        return "[RÉSULTAT SQL]\nAucun résultat trouvé pour cette requête."

    lines = ["[RÉSULTAT SQL — CHIFFRES EXACTS, NE PAS MODIFIER]"]

    for row in rows[:20]:
        parts = []
        for key, val in row.items():
            if hasattr(val, 'strftime'):
                val = _format_date_fr(str(val))
            elif isinstance(val, str) and re.match(r'^\d{4}-\d{2}-\d{2}( \d{2}:\d{2}:\d{2})?$', val):  # 1.6.055
                val = _format_date_fr(val)
            parts.append(f"{key}: {val}")
        lines.append(" | ".join(parts))

    # V111: force explicit newline separators when listing multiple draws
    # to prevent Gemini from collapsing rows into a single line in SSE output
    if len(rows) > 3:
        lines.insert(1, "(UN tirage par ligne — ne JAMAIS coller deux tirages sur la même ligne)")

    if len(rows) > 20:
        lines.append(f"... ({len(rows)} résultats au total, 20 premiers affichés)")

    lines.append("[/RÉSULTAT SQL]")

    return "\n".join(lines)
