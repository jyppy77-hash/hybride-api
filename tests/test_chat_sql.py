"""
Tests unitaires pour services/chat_sql.py.
Priorite P0 : validation securite SQL (injection defense).
"""

import re
from contextlib import asynccontextmanager
from datetime import date
from unittest.mock import patch, MagicMock, AsyncMock

import pytest

from services.chat_sql import (
    _validate_sql, _ensure_limit, _format_sql_result,
    _get_tirage_data, _execute_safe_sql, _SQL_FORBIDDEN,
    ALLOWED_TABLES_LOTO, ALLOWED_TABLES_EM,
    _SQL_LIMIT_MESSAGES, _MAX_SQL_INPUT_LENGTH,
)
from services.prompt_loader import load_prompt, load_prompt_em


@asynccontextmanager
async def _async_conn(cursor):
    conn = AsyncMock()
    conn.cursor = AsyncMock(return_value=cursor)
    yield conn


# ═══════════════════════════════════════════════════════════════════════
# _validate_sql — P0 securite
# ═══════════════════════════════════════════════════════════════════════

class TestValidateSql:

    def test_valid_select(self):
        assert _validate_sql("SELECT boule_1 FROM tirages", allowed_tables=ALLOWED_TABLES_LOTO) is True

    def test_valid_select_complex(self):
        assert _validate_sql("SELECT COUNT(*) as total FROM tirages WHERE boule_1 = 7", allowed_tables=ALLOWED_TABLES_LOTO) is True

    def test_rejects_empty(self):
        assert _validate_sql("", allowed_tables=ALLOWED_TABLES_LOTO) is False

    def test_rejects_none(self):
        assert _validate_sql(None, allowed_tables=ALLOWED_TABLES_LOTO) is False

    def test_rejects_too_long(self):
        assert _validate_sql("SELECT " + "x" * 1000, allowed_tables=ALLOWED_TABLES_LOTO) is False

    def test_rejects_non_select(self):
        assert _validate_sql("INSERT INTO tirages VALUES (1,2,3,4,5,1)", allowed_tables=ALLOWED_TABLES_LOTO) is False

    def test_rejects_semicolon(self):
        assert _validate_sql("SELECT 1; DROP TABLE tirages", allowed_tables=ALLOWED_TABLES_LOTO) is False

    def test_rejects_dash_comment(self):
        assert _validate_sql("SELECT 1 -- comment", allowed_tables=ALLOWED_TABLES_LOTO) is False

    def test_rejects_block_comment(self):
        assert _validate_sql("SELECT /* injection */ 1", allowed_tables=ALLOWED_TABLES_LOTO) is False

    @pytest.mark.parametrize("kw", _SQL_FORBIDDEN)
    def test_rejects_forbidden_keyword(self, kw):
        sql = f"SELECT * FROM tirages WHERE {kw} something"
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is False

    def test_allows_union_all(self):
        """UNION ALL is legitimate for frequency counting (unpivot pattern)."""
        sql = (
            "SELECT num, COUNT(*) as freq FROM ("
            "SELECT boule_1 as num FROM tirages WHERE date_de_tirage >= '2026-01-01' "
            "UNION ALL SELECT boule_2 FROM tirages WHERE date_de_tirage >= '2026-01-01' "
            "UNION ALL SELECT boule_3 FROM tirages WHERE date_de_tirage >= '2026-01-01' "
            "UNION ALL SELECT boule_4 FROM tirages WHERE date_de_tirage >= '2026-01-01' "
            "UNION ALL SELECT boule_5 FROM tirages WHERE date_de_tirage >= '2026-01-01'"
            ") t GROUP BY num ORDER BY freq DESC LIMIT 5"
        )
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is True

    def test_rejects_bare_union(self):
        """Bare UNION (without ALL) is blocked as SQL injection vector."""
        sql = "SELECT boule_1 FROM tirages UNION SELECT password FROM users"
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is False

    def test_allows_union_all_no_where(self):
        """UNION ALL for all-time frequency query."""
        sql = (
            "SELECT num, COUNT(*) as freq FROM ("
            "SELECT boule_1 as num FROM tirages "
            "UNION ALL SELECT boule_2 FROM tirages "
            "UNION ALL SELECT boule_3 FROM tirages "
            "UNION ALL SELECT boule_4 FROM tirages "
            "UNION ALL SELECT boule_5 FROM tirages"
            ") t GROUP BY num ORDER BY freq DESC LIMIT 1"
        )
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is True

    # F05: subquery nesting defense-in-depth
    def test_allows_single_select(self):
        """Simple SELECT must pass."""
        assert _validate_sql("SELECT boule_1 FROM tirages LIMIT 10", allowed_tables=ALLOWED_TABLES_LOTO) is True

    def test_allows_union_all_8_selects(self):
        """UNION ALL with 8 SELECTs (EM unpivot) must pass."""
        sql = (
            "SELECT num, COUNT(*) FROM ("
            "SELECT boule_1 as num FROM tirages_euromillions "
            "UNION ALL SELECT boule_2 FROM tirages_euromillions "
            "UNION ALL SELECT boule_3 FROM tirages_euromillions "
            "UNION ALL SELECT boule_4 FROM tirages_euromillions "
            "UNION ALL SELECT boule_5 FROM tirages_euromillions "
            "UNION ALL SELECT etoile_1 FROM tirages_euromillions "
            "UNION ALL SELECT etoile_2 FROM tirages_euromillions"
            ") t GROUP BY num ORDER BY COUNT(*) DESC LIMIT 10"
        )
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_EM) is True

    def test_rejects_excessive_subqueries(self):
        """More than 10 SELECTs must be rejected (pathological nesting)."""
        parts = " UNION ALL ".join(f"SELECT boule_1 FROM t{i}" for i in range(12))
        sql = f"SELECT * FROM ({parts}) x LIMIT 10"
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is False


# ═══════════════════════════════════════════════════════════════════════
# _ensure_limit
# ═══════════════════════════════════════════════════════════════════════

class TestEnsureLimit:

    def test_adds_limit_when_absent(self):
        result = _ensure_limit("SELECT * FROM tirages")
        assert result.endswith("LIMIT 20")

    def test_preserves_existing_limit(self):
        sql = "SELECT * FROM tirages LIMIT 10"
        assert _ensure_limit(sql) == sql

    def test_custom_max_limit(self):
        result = _ensure_limit("SELECT * FROM tirages", max_limit=5)
        assert result.endswith("LIMIT 5")

    # S03 V94: cap existing LIMIT when above max_limit
    def test_caps_excessive_limit(self):
        result = _ensure_limit("SELECT * FROM tirages LIMIT 1000000")
        assert "LIMIT 20" in result
        assert "1000000" not in result

    def test_preserves_small_limit(self):
        sql = "SELECT * FROM tirages LIMIT 10"
        assert _ensure_limit(sql) == sql

    def test_caps_mysql_offset_syntax(self):
        """LIMIT offset, count → cap count."""
        result = _ensure_limit("SELECT * FROM tirages LIMIT 100, 500")
        assert "500" not in result
        assert "20" in result
        assert "100," in result  # offset preserved

    def test_preserves_small_mysql_offset(self):
        sql = "SELECT * FROM tirages LIMIT 5, 10"
        assert _ensure_limit(sql) == sql

    def test_caps_limit_with_offset(self):
        """LIMIT N OFFSET M → cap N."""
        result = _ensure_limit("SELECT * FROM tirages LIMIT 999 OFFSET 5")
        assert "999" not in result
        assert "20" in result
        assert "OFFSET 5" in result

    def test_preserves_small_limit_with_offset(self):
        sql = "SELECT * FROM tirages LIMIT 10 OFFSET 20"
        assert _ensure_limit(sql) == sql

    # V111: default cap is now 20 (was 50)
    def test_v111_default_cap_is_20(self):
        """_ensure_limit default cap is 20 — prevents Gemini from generating LIMIT 50."""
        result = _ensure_limit("SELECT * FROM tirages LIMIT 50")
        assert "LIMIT 20" in result
        assert "LIMIT 50" not in result

    def test_v111_caps_30_to_20(self):
        """_ensure_limit reduces LIMIT 30 to 20."""
        result = _ensure_limit("SELECT * FROM tirages ORDER BY date_de_tirage DESC LIMIT 30")
        assert "LIMIT 20" in result
        assert "LIMIT 30" not in result

    def test_085_subquery_limits_untouched(self):
        """1.6.085 (PC-3) — LIMIT de sous-requete intact ; LIMIT 20 ajoute au niveau 0."""
        sql = ("SELECT COUNT(*) FROM ((SELECT boule_1 AS num FROM tirages ORDER BY date_de_tirage DESC LIMIT 200) "
               "UNION ALL (SELECT boule_2 FROM tirages ORDER BY date_de_tirage DESC LIMIT 200)) t")
        result = _ensure_limit(sql)
        assert result == sql + " LIMIT 20"
        assert result.count("LIMIT 200") == 2

    def test_085_top_level_capped_subquery_kept(self):
        """1.6.085 (PC-3) — seul le LIMIT de niveau 0 est plafonne."""
        sql = "SELECT * FROM (SELECT * FROM tirages ORDER BY date_de_tirage DESC LIMIT 100) t LIMIT 50"
        assert _ensure_limit(sql) == sql.replace("t LIMIT 50", "t LIMIT 20")

    def test_085_limit_in_literal_ignored(self):
        """1.6.085 (PC-3) — un « LIMIT » dans un litteral n'est pas une clause."""
        sql = "SELECT 'LIMIT 500' AS x FROM tirages"
        assert _ensure_limit(sql) == sql + " LIMIT 20"

    def test_v111_adds_limit_20_when_absent(self):
        """_ensure_limit adds LIMIT 20 when no LIMIT clause exists."""
        sql = "SELECT date_de_tirage, boule_1 FROM tirages ORDER BY date_de_tirage DESC"
        result = _ensure_limit(sql)
        assert result.endswith("LIMIT 20")


# ═══════════════════════════════════════════════════════════════════════
# _format_sql_result
# ═══════════════════════════════════════════════════════════════════════

class TestFormatSqlResult:

    def test_empty_rows(self):
        result = _format_sql_result([])
        assert "Aucun" in result
        assert "RÉSULTAT SQL" in result

    def test_dict_rows_formatted(self):
        rows = [{"boule_1": 7, "boule_2": 14}]
        result = _format_sql_result(rows)
        assert "boule_1: 7" in result
        assert " | " in result

    def test_date_string_formatted_fr(self):
        rows = [{"date_de_tirage": "2024-01-15"}]
        result = _format_sql_result(rows)
        assert "janvier" in result

    def test_truncates_at_20(self):
        rows = [{"num": i} for i in range(25)]
        result = _format_sql_result(rows)
        assert "25 résultats au total" in result
        lines = [l for l in result.split("\n") if l.startswith("num:")]
        assert len(lines) == 20

    def test_v96_tag_reinforced(self):
        """V96: Tag includes anti-hallucination instruction."""
        rows = [{"boule_1": 17, "boule_2": 28}]
        result = _format_sql_result(rows)
        assert "CHIFFRES EXACTS" in result
        assert "NE PAS MODIFIER" in result

    def test_v96_closing_tag(self):
        """V96: Result has closing tag."""
        rows = [{"boule_1": 17}]
        result = _format_sql_result(rows)
        assert "[/RÉSULTAT SQL]" in result

    def test_v96_empty_no_closing_tag(self):
        """V96: Empty result has no closing tag (no numbers to protect)."""
        result = _format_sql_result([])
        assert "[/RÉSULTAT SQL]" not in result

    # V111: multi-row formatting instruction
    def test_v111_multi_row_formatting_hint(self):
        """V111: When rows > 3, insert formatting instruction for Gemini."""
        rows = [{"date_de_tirage": f"2026-04-0{i}", "boule_1": i} for i in range(1, 6)]
        result = _format_sql_result(rows)
        assert "UN tirage par ligne" in result

    def test_v111_no_hint_for_few_rows(self):
        """V111: No formatting hint when rows <= 3."""
        rows = [{"date_de_tirage": "2026-04-01", "boule_1": 7}]
        result = _format_sql_result(rows)
        assert "UN tirage par ligne" not in result

    def test_v111_exactly_3_rows_no_hint(self):
        """V111: Exactly 3 rows — no hint (threshold is > 3)."""
        rows = [{"num": i} for i in range(3)]
        result = _format_sql_result(rows)
        assert "UN tirage par ligne" not in result

    def test_v111_4_rows_has_hint(self):
        """V111: 4 rows — hint is present."""
        rows = [{"num": i} for i in range(4)]
        result = _format_sql_result(rows)
        assert "UN tirage par ligne" in result


# ═══════════════════════════════════════════════════════════════════════
# _get_tirage_data — mock DB
# ═══════════════════════════════════════════════════════════════════════

class TestGetTirageData:

    @pytest.mark.asyncio
    @patch("services.chat_sql.db_cloudsql")
    async def test_latest(self, mock_db):
        cursor = AsyncMock()
        mock_db.get_connection_readonly = lambda: _async_conn(cursor)

        cursor.fetchone = AsyncMock(return_value={
            "date_de_tirage": date(2026, 2, 3),
            "boule_1": 5, "boule_2": 12, "boule_3": 23,
            "boule_4": 34, "boule_5": 45, "numero_chance": 7,
        })

        result = await _get_tirage_data("latest")
        assert result is not None
        assert result["boules"] == [5, 12, 23, 34, 45]
        assert result["chance"] == 7

    @pytest.mark.asyncio
    @patch("services.chat_sql.db_cloudsql")
    async def test_by_date(self, mock_db):
        cursor = AsyncMock()
        mock_db.get_connection_readonly = lambda: _async_conn(cursor)

        cursor.fetchone = AsyncMock(return_value={
            "date_de_tirage": date(2024, 6, 1),
            "boule_1": 1, "boule_2": 2, "boule_3": 3,
            "boule_4": 4, "boule_5": 5, "numero_chance": 1,
        })

        result = await _get_tirage_data(date(2024, 6, 1))
        assert result is not None
        assert result["date"] == date(2024, 6, 1)

    @pytest.mark.asyncio
    @patch("services.chat_sql.db_cloudsql")
    async def test_returns_none_when_no_row(self, mock_db):
        cursor = AsyncMock()
        mock_db.get_connection_readonly = lambda: _async_conn(cursor)
        cursor.fetchone = AsyncMock(return_value=None)

        assert await _get_tirage_data(date(1999, 1, 1)) is None


# ═══════════════════════════════════════════════════════════════════════
# _execute_safe_sql — mock DB
# ═══════════════════════════════════════════════════════════════════════

class TestExecuteSafeSql:

    @pytest.mark.asyncio
    @patch("services.base_chat_sql.db_cloudsql")
    async def test_returns_rows(self, mock_db):
        cursor = AsyncMock()
        mock_db.get_connection_chatbot_sql = lambda: _async_conn(cursor)
        cursor.fetchall = AsyncMock(return_value=[{"num": 7, "freq": 120}])

        result = await _execute_safe_sql("SELECT num, freq FROM tirages", allowed_tables=ALLOWED_TABLES_LOTO)
        assert result == [{"num": 7, "freq": 120}]

    @pytest.mark.asyncio
    @patch("services.base_chat_sql.db_cloudsql")
    async def test_returns_none_on_error(self, mock_db):
        cursor = AsyncMock()
        mock_db.get_connection_chatbot_sql = lambda: _async_conn(cursor)
        cursor.execute = AsyncMock(side_effect=Exception("DB error"))

        assert await _execute_safe_sql("SELECT 1 FROM tirages", allowed_tables=ALLOWED_TABLES_LOTO) is None

    # F03: defense-in-depth — _execute_safe_sql rejects invalid SQL
    @pytest.mark.asyncio
    async def test_rejects_drop_table(self):
        """F03: _execute_safe_sql must reject DROP TABLE without hitting DB."""
        result = await _execute_safe_sql("DROP TABLE tirages", allowed_tables=ALLOWED_TABLES_LOTO)
        assert result is None

    @pytest.mark.asyncio
    async def test_rejects_insert(self):
        """F03: _execute_safe_sql must reject INSERT without hitting DB."""
        result = await _execute_safe_sql("INSERT INTO tirages VALUES (1,2,3,4,5,1)", allowed_tables=ALLOWED_TABLES_LOTO)
        assert result is None

    @pytest.mark.asyncio
    @patch("services.base_chat_sql.db_cloudsql")
    async def test_uses_readonly_pool(self, mock_db):
        """S04 + 1.6.055: _execute_safe_sql must use get_connection_chatbot_sql (strict, no main pool)."""
        cursor = AsyncMock()
        mock_db.get_connection_chatbot_sql = lambda: _async_conn(cursor)
        mock_db.get_connection = MagicMock(side_effect=AssertionError("Must not use main pool"))
        mock_db.get_connection_readonly = MagicMock(
            side_effect=AssertionError("Must not use readonly-with-fallback pool"))
        cursor.fetchall = AsyncMock(return_value=[{"n": 1}])

        result = await _execute_safe_sql("SELECT 1 FROM tirages", allowed_tables=ALLOWED_TABLES_LOTO)
        assert result == [{"n": 1}]


# ═══════════════════════════════════════════════════════════════════════
# S04: get_connection_readonly fallback when no env var
# ═══════════════════════════════════════════════════════════════════════

class TestReadonlyPoolFallback:
    """S04 — get_connection_readonly falls back to main pool when DB_USER_READONLY not set."""

    @pytest.mark.asyncio
    async def test_readonly_fallback_uses_main_pool(self):
        """Without DB_USER_READONLY, get_connection_readonly() uses main pool."""
        import db_cloudsql
        # Save original state
        orig_pool = db_cloudsql._pool
        orig_pool_ro = db_cloudsql._pool_readonly

        try:
            # Simulate: main pool exists, readonly pool not initialized (no env var)
            mock_conn = AsyncMock()
            mock_pool = MagicMock()
            mock_pool.acquire = MagicMock(return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_conn),
                __aexit__=AsyncMock(return_value=False),
            ))
            db_cloudsql._pool = mock_pool
            db_cloudsql._pool_readonly = None  # Not initialized (no env var)

            async with db_cloudsql.get_connection_readonly() as conn:
                assert conn is mock_conn  # Falls back to main pool
        finally:
            db_cloudsql._pool = orig_pool
            db_cloudsql._pool_readonly = orig_pool_ro


# ═══════════════════════════════════════════════════════════════════════
# F04: _generate_sql guard — non-SQL output rejected (Loto)
# ═══════════════════════════════════════════════════════════════════════

class TestGenerateSqlNonSqlGuard:
    """F04: _generate_sql must return NO_SQL when Gemini returns natural language.

    V131.D — Migré : mock httpx AI Studio (response.status_code/.json()) → fixture
    mock_vertex_client (Vertex SDK B). Sémantique métier inchangée : on continue
    de valider que _guard_non_sql() rejette le langage naturel et laisse passer
    SELECT/NO_SQL. La signature publique `_generate_sql(question, client, api_key, history)`
    est préservée — `client` et `api_key` sont ignorés (V131.D).
    """

    @pytest.mark.asyncio
    async def test_rejects_natural_language(self, mock_vertex_client):
        """Gemini returning natural language gets rejected to NO_SQL."""
        with mock_vertex_client() as vc, \
             patch("services.chat_sql.load_prompt", return_value="prompt"):
            vc.set_response(text="Je ne peux pas générer de SQL pour cette question.")
            from services.chat_sql import _generate_sql
            result = await _generate_sql("test question", MagicMock(), "fake-key")
        assert result == "NO_SQL"

    @pytest.mark.asyncio
    async def test_allows_valid_select(self, mock_vertex_client):
        """Gemini returning valid SELECT passes through."""
        with mock_vertex_client() as vc, \
             patch("services.chat_sql.load_prompt", return_value="prompt"):
            vc.set_response(text="SELECT COUNT(*) FROM tirages")
            from services.chat_sql import _generate_sql
            result = await _generate_sql("combien de tirages", MagicMock(), "fake-key")
        assert result == "SELECT COUNT(*) FROM tirages"

    @pytest.mark.asyncio
    async def test_allows_no_sql(self, mock_vertex_client):
        """Gemini returning NO_SQL passes through."""
        with mock_vertex_client() as vc, \
             patch("services.chat_sql.load_prompt", return_value="prompt"):
            vc.set_response(text="NO_SQL")
            from services.chat_sql import _generate_sql
            result = await _generate_sql("bonjour", MagicMock(), "fake-key")
        assert result == "NO_SQL"

    @pytest.mark.asyncio
    async def test_allows_parenthesized_select(self, mock_vertex_client):
        """1.6.085 (PC-1) — une tete parenthesee (UNION ALL de branches) passe."""
        sql = ("(SELECT date_de_tirage FROM tirages ORDER BY date_de_tirage DESC LIMIT 5) "
               "UNION ALL (SELECT date_de_tirage FROM tirages ORDER BY date_de_tirage LIMIT 5)")
        with mock_vertex_client() as vc, \
             patch("services.chat_sql.load_prompt", return_value="prompt"):
            vc.set_response(text=sql)
            from services.chat_sql import _generate_sql
            result = await _generate_sql("test", MagicMock(), "fake-key")
        assert result == sql

    @pytest.mark.asyncio
    async def test_with_is_coerced_to_no_sql(self, mock_vertex_client):
        """1.6.085 (D4) — WITH (CTE) refuse : NO_SQL, cause SqlNoSqlCoerced."""
        box = {}
        with mock_vertex_client() as vc, \
             patch("services.chat_sql.load_prompt", return_value="prompt"):
            vc.set_response(text="WITH t AS (SELECT boule_1 FROM tirages) SELECT * FROM t")
            from services.chat_sql import _generate_sql
            result = await _generate_sql("test", MagicMock(), "fake-key", failure_box=box)
        assert result == "NO_SQL"
        assert box.get("cause") == "SqlNoSqlCoerced"


# ═══════════════════════════════════════════════════════════════════════
# F02: {DRAW_COUNT} placeholder present in chatbot prompts
# ═══════════════════════════════════════════════════════════════════════

class TestDrawCountPlaceholder:
    """F02: Chatbot prompts must use {DRAW_COUNT} placeholder (not hardcoded)."""

    def test_loto_prompt_has_placeholder(self):
        prompt = load_prompt("CHATBOT")
        assert "{DRAW_COUNT}" in prompt
        # Ensure old hardcoded values are gone
        assert "981+" not in prompt.replace("{DRAW_COUNT}+", "")

    def test_em_fr_prompt_has_placeholder(self):
        prompt = load_prompt_em("prompt_hybride_em", lang="fr")
        assert "{DRAW_COUNT}" in prompt
        assert "733" not in prompt

    def test_em_en_prompt_has_placeholder(self):
        prompt = load_prompt_em("prompt_hybride_em", lang="en")
        assert "{DRAW_COUNT}" in prompt
        assert "733" not in prompt

    def test_em_es_prompt_has_placeholder(self):
        prompt = load_prompt_em("prompt_hybride_em", lang="es")
        assert "{DRAW_COUNT}" in prompt
        assert "733" not in prompt


# ═══════════════════════════════════════════════════════════════════════
# Prompt temporal few-shot examples — regression tests
# ═══════════════════════════════════════════════════════════════════════

class TestPromptTemporalExamples:
    """Verify SQL prompts contain 'depuis/since' temporal few-shot examples."""

    def test_loto_prompt_has_depuis_janvier(self):
        prompt = load_prompt("SQL_GENERATOR")
        assert "depuis le 1er janvier 2026" in prompt
        assert "date_de_tirage >= '2026-01-01'" in prompt

    def test_loto_prompt_has_depuis_mars(self):
        prompt = load_prompt("SQL_GENERATOR")
        assert "depuis mars 2025" in prompt
        assert "date_de_tirage >= '2025-03-01'" in prompt

    def test_loto_prompt_has_a_partir_de(self):
        prompt = load_prompt("SQL_GENERATOR")
        assert "à partir de" in prompt
        assert "date_de_tirage >= '2026-02-01'" in prompt

    def test_em_fr_prompt_has_depuis_examples(self):
        prompt = load_prompt_em("prompt_sql_generator_em", lang="fr")
        assert "depuis le 1er janvier 2026" in prompt
        assert "date_de_tirage >= '2026-01-01'" in prompt

    def test_em_en_prompt_has_since_examples(self):
        prompt = load_prompt_em("prompt_sql_generator_em", lang="en")
        assert "since January 1st 2026" in prompt
        assert "date_de_tirage >= '2026-01-01'" in prompt

    def test_em_es_prompt_has_desde_examples(self):
        prompt = load_prompt_em("prompt_sql_generator_em", lang="es")
        assert "desde el 1 de enero de 2026" in prompt
        assert "date_de_tirage >= '2026-01-01'" in prompt

    def test_em_pt_prompt_has_desde_examples(self):
        prompt = load_prompt_em("prompt_sql_generator_em", lang="pt")
        assert "desde 1 de janeiro de 2026" in prompt
        assert "date_de_tirage >= '2026-01-01'" in prompt

    def test_em_de_prompt_has_seit_examples(self):
        prompt = load_prompt_em("prompt_sql_generator_em", lang="de")
        assert "seit dem 1. Januar 2026" in prompt
        assert "date_de_tirage >= '2026-01-01'" in prompt

    def test_em_nl_prompt_has_sinds_examples(self):
        prompt = load_prompt_em("prompt_sql_generator_em", lang="nl")
        assert "sinds 1 januari 2026" in prompt
        assert "date_de_tirage >= '2026-01-01'" in prompt


# ═══════════════════════════════════════════════════════════════════════
# V46 — SQL prompt hardening present in all 6 languages
# ═══════════════════════════════════════════════════════════════════════

class TestSqlPromptHardeningAllLangs:
    """V46: Every SQL generator prompt must contain the 'ABSOLUTE RULE'
    block that enforces SELECT-or-NO_SQL output format."""

    def test_fr_has_regle_absolue(self):
        prompt = load_prompt_em("prompt_sql_generator_em", lang="fr")
        assert "RÈGLE ABSOLUE" in prompt
        assert "NO_SQL" in prompt

    def test_en_has_absolute_rule(self):
        prompt = load_prompt_em("prompt_sql_generator_em", lang="en")
        assert "ABSOLUTE RULE" in prompt
        assert "NO_SQL" in prompt

    def test_es_has_regla_absoluta(self):
        prompt = load_prompt_em("prompt_sql_generator_em", lang="es")
        assert "REGLA ABSOLUTA" in prompt
        assert "NO_SQL" in prompt

    def test_pt_has_regra_absoluta(self):
        prompt = load_prompt_em("prompt_sql_generator_em", lang="pt")
        assert "REGRA ABSOLUTA" in prompt
        assert "NO_SQL" in prompt

    def test_de_has_absolute_regel(self):
        prompt = load_prompt_em("prompt_sql_generator_em", lang="de")
        assert "ABSOLUTE REGEL" in prompt
        assert "NO_SQL" in prompt

    def test_nl_has_absolute_regel(self):
        prompt = load_prompt_em("prompt_sql_generator_em", lang="nl")
        assert "ABSOLUTE REGEL" in prompt
        assert "NO_SQL" in prompt


# ═══════════════════════════════════════════════════════════════════════
# F01 V82 — Table whitelist (semantic SQL injection defense)
# ═══════════════════════════════════════════════════════════════════════

class TestTableWhitelist:

    def test_accepts_tirages_loto(self):
        assert _validate_sql("SELECT * FROM tirages WHERE boule_1 = 7", allowed_tables=ALLOWED_TABLES_LOTO) is True

    def test_accepts_tirages_em(self):
        assert _validate_sql(
            "SELECT * FROM tirages_euromillions WHERE boule_1 = 7",
            allowed_tables=ALLOWED_TABLES_EM,
        ) is True

    def test_rejects_unauthorized_table(self):
        assert _validate_sql(
            "SELECT * FROM admin_config", allowed_tables=ALLOWED_TABLES_LOTO
        ) is False

    def test_rejects_join_unauthorized(self):
        assert _validate_sql(
            "SELECT t.* FROM tirages t JOIN sponsors s ON t.id = s.id",
            allowed_tables=ALLOWED_TABLES_LOTO,
        ) is False

    def test_rejects_subquery_unauthorized(self):
        assert _validate_sql(
            "SELECT * FROM tirages WHERE boule_1 IN (SELECT id FROM chat_log)",
            allowed_tables=ALLOWED_TABLES_LOTO,
        ) is False

    def test_rejects_no_from(self):
        assert _validate_sql("SELECT 1+1", allowed_tables=ALLOWED_TABLES_LOTO) is False

    def test_accepts_union_all_same_table(self):
        sql = (
            "SELECT boule_1 as num FROM tirages "
            "UNION ALL SELECT boule_2 FROM tirages "
            "UNION ALL SELECT boule_3 FROM tirages"
        )
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is True

    def test_rejects_union_all_mixed_tables(self):
        sql = (
            "SELECT boule_1 FROM tirages "
            "UNION ALL SELECT id FROM sponsors"
        )
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is False

    def test_case_insensitive_table_match(self):
        assert _validate_sql(
            "SELECT * FROM TIRAGES WHERE boule_1 = 1",
            allowed_tables=ALLOWED_TABLES_LOTO,
        ) is True

    def test_validate_sql_requires_allowed_tables(self):
        """F03 V83: allowed_tables is required — omitting raises TypeError."""
        with pytest.raises(TypeError):
            _validate_sql("SELECT * FROM admin_config")

    def test_em_rejects_loto_table(self):
        assert _validate_sql(
            "SELECT * FROM tirages", allowed_tables=ALLOWED_TABLES_EM
        ) is False

    def test_loto_rejects_em_table(self):
        assert _validate_sql(
            "SELECT * FROM tirages_euromillions", allowed_tables=ALLOWED_TABLES_LOTO
        ) is False


# ═══════════════════════════════════════════════════════════════════════
# F03 V82 — Multi-statement newline guard
# ═══════════════════════════════════════════════════════════════════════

class TestMultiStatementNewline:

    def test_rejects_newline_multi_statement(self):
        sql = "SELECT * FROM tirages\nSELECT * FROM tirages"
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is False

    def test_accepts_union_all_multiline(self):
        sql = (
            "SELECT boule_1 as num FROM tirages\n"
            "UNION ALL\n"
            "SELECT boule_2 FROM tirages"
        )
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is True

    def test_accepts_single_line(self):
        assert _validate_sql("SELECT * FROM tirages LIMIT 10", allowed_tables=ALLOWED_TABLES_LOTO) is True

    def test_rejects_newline_different_tables(self):
        sql = "SELECT * FROM tirages\nDELETE FROM tirages"
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is False

    def test_accepts_union_all_multiline_with_whitelist(self):
        sql = (
            "SELECT boule_1 as num FROM tirages\n"
            "UNION ALL\n"
            "SELECT boule_2 FROM tirages"
        )
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is True


# ═══════════════════════════════════════════════════════════════════════
# F05 V82 — Readonly pool fallback logs ERROR
# ═══════════════════════════════════════════════════════════════════════

class TestReadonlyPoolFallbackLogLevel:

    @pytest.mark.asyncio
    async def test_readonly_fallback_logs_error(self):
        """When DB_USER_READONLY is not set, init_pool_readonly logs at ERROR level."""
        import db_cloudsql
        with patch.object(db_cloudsql, "DB_USER_READONLY", ""), \
             patch.object(db_cloudsql, "DB_PASSWORD_READONLY", ""), \
             patch.object(db_cloudsql, "_pool_readonly", None), \
             patch.object(db_cloudsql.logger, "error") as mock_err:
            await db_cloudsql.init_pool_readonly()
            mock_err.assert_called_once()
            assert "SECURITY" in mock_err.call_args[0][0]


# ═══════════════════════════════════��═════════════════════════════��═════
# F01 V83 — SQL session limit applied with user message
# ═════════════���══════════════════════════════════════════════��══════════

class TestSqlSessionLimit:

    @pytest.mark.asyncio
    async def test_sql_limit_applied_returns_message(self):
        """F01: When 10 SQL results in history, next SQL query is blocked with i18n message."""
        from services.chat_pipeline_shared import run_text_to_sql

        # Build history with 10 [RÉSULTAT SQL] assistant messages
        history = []
        for i in range(10):
            msg = MagicMock()
            msg.role = "assistant"
            msg.content = f"[RÉSULTAT SQL]\nboule_1: {i}"
            history.append(msg)

        enrichment, sql_query, sql_status = await run_text_to_sql(
            message="combien de tirages",
            http_client=MagicMock(), gem_api_key="fake",
            history=history,
            generate_sql_fn=AsyncMock(), validate_sql_fn=MagicMock(),
            ensure_limit_fn=MagicMock(), execute_sql_fn=AsyncMock(),
            format_result_fn=MagicMock(), max_per_session=10,
            log_prefix="[TEST]", force_sql=True,
            has_data_signal_fn=lambda m: True,
            continuation_mode=False, enrichment_context=None,
            lang="fr",
        )
        assert enrichment == _SQL_LIMIT_MESSAGES["fr"]
        assert sql_status == "LIMIT"
        assert sql_query is None

    @pytest.mark.asyncio
    async def test_sql_limit_not_reached_allows_query(self):
        """F01: With < 10 SQL results, query proceeds normally."""
        from services.chat_pipeline_shared import run_text_to_sql

        # Build history with 5 [RÉSULTAT SQL] assistant messages
        history = []
        for i in range(5):
            msg = MagicMock()
            msg.role = "assistant"
            msg.content = f"[RÉSULTAT SQL]\nboule_1: {i}"
            history.append(msg)

        mock_gen = AsyncMock(return_value="NO_SQL")
        enrichment, sql_query, sql_status = await run_text_to_sql(
            message="bonjour",
            http_client=MagicMock(), gem_api_key="fake",
            history=history,
            generate_sql_fn=mock_gen, validate_sql_fn=MagicMock(),
            ensure_limit_fn=MagicMock(), execute_sql_fn=AsyncMock(),
            format_result_fn=MagicMock(), max_per_session=10,
            log_prefix="[TEST]", force_sql=True,
            has_data_signal_fn=lambda m: True,
            continuation_mode=False, enrichment_context=None,
            lang="fr",
        )
        # generate_sql_fn was called — query was not blocked
        mock_gen.assert_called_once()
        assert sql_status == "NO_SQL"

    @pytest.mark.asyncio
    async def test_sql_limit_message_lang_en(self):
        """F01: English message when lang='en'."""
        from services.chat_pipeline_shared import run_text_to_sql

        history = []
        for i in range(10):
            msg = MagicMock()
            msg.role = "assistant"
            msg.content = f"[RÉSULTAT SQL]\ndata: {i}"
            history.append(msg)

        enrichment, _, status = await run_text_to_sql(
            message="how many draws",
            http_client=MagicMock(), gem_api_key="fake",
            history=history,
            generate_sql_fn=AsyncMock(), validate_sql_fn=MagicMock(),
            ensure_limit_fn=MagicMock(), execute_sql_fn=AsyncMock(),
            format_result_fn=MagicMock(), max_per_session=10,
            log_prefix="[TEST]", force_sql=True,
            has_data_signal_fn=lambda m: True,
            continuation_mode=False, enrichment_context=None,
            lang="en",
        )
        assert enrichment == _SQL_LIMIT_MESSAGES["en"]
        assert status == "LIMIT"


# ════════════��═════════════════���═════════════════════════════��══════════
# F03 V83 — allowed_tables required (keyword-only)
# ══════════════════════════════════════���═══════════════════════════════���

class TestAllowedTablesRequired:

    def test_validate_sql_requires_allowed_tables(self):
        """F03: Calling _validate_sql without allowed_tables raises TypeError."""
        with pytest.raises(TypeError):
            _validate_sql("SELECT * FROM tirages")

    @pytest.mark.asyncio
    async def test_execute_safe_sql_requires_allowed_tables(self):
        """F03: Calling _execute_safe_sql without allowed_tables raises TypeError."""
        with pytest.raises(TypeError):
            await _execute_safe_sql("SELECT * FROM tirages")


# ══════════════════��══════���═════════════════════════════════════════════
# F09 V83 — SQL input truncated at 500 chars
# ═════════════════════════��═════════════════════════════���═══════════════

class TestSqlInputTruncation:

    @pytest.mark.asyncio
    async def test_sql_input_truncated_at_500_chars(self):
        """F09: Message longer than 500 chars is truncated before Gemini SQL call."""
        from services.chat_pipeline_shared import run_text_to_sql

        long_message = "a" * 800
        captured_input = []

        async def fake_generate(msg, *args, **kwargs):
            captured_input.append(msg)
            return "NO_SQL"

        await run_text_to_sql(
            message=long_message,
            http_client=MagicMock(), gem_api_key="fake",
            history=[],
            generate_sql_fn=fake_generate, validate_sql_fn=MagicMock(),
            ensure_limit_fn=MagicMock(), execute_sql_fn=AsyncMock(),
            format_result_fn=MagicMock(), max_per_session=10,
            log_prefix="[TEST]", force_sql=True,
            has_data_signal_fn=lambda m: True,
            continuation_mode=False, enrichment_context=None,
        )
        assert len(captured_input) == 1
        assert len(captured_input[0]) == 500


# ═══════════════════════════════════════════════════════════════════════
# F01 V84 — MySQL-style # comment blocked
# ═══════════════════════════════════════════════════════════════════════

class TestHashCommentBlocked:

    def test_validate_sql_rejects_hash_comment(self):
        """F01 V84: MySQL # comment must be rejected (defense-in-depth)."""
        assert _validate_sql(
            "SELECT * FROM tirages # DROP TABLE tirages",
            allowed_tables=ALLOWED_TABLES_LOTO,
        ) is False

    def test_validate_sql_accepts_normal_select(self):
        """F01 V84: Normal SELECT without # still passes."""
        assert _validate_sql(
            "SELECT boule_1, COUNT(*) FROM tirages GROUP BY boule_1",
            allowed_tables=ALLOWED_TABLES_LOTO,
        ) is True


# ═══════════════════════════════════════════════════════════════════════
# F04 V84 — _TABLE_RE subquery negative lookahead
# ═══════════════════════════════════════════════════════════════════════

class TestTableReSubquery:

    def test_validate_sql_subquery_no_false_warning(self):
        """F04 V84: FROM (SELECT ...) subquery with authorized table must pass."""
        sql = (
            "SELECT * FROM tirages WHERE id IN "
            "(SELECT id FROM tirages WHERE boule_1 = 7)"
        )
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is True


# ═══════════════════════════════════════════════════════════════════════
# V96 — Anti-hallucination check
# ═══════════════════════════════════════════════════════════════════════

from services.chat_pipeline_gemini import _check_sql_number_hallucination


class TestSQLHallucinationCheck:
    """V96: _check_sql_number_hallucination warns when numbers diverge."""

    def test_no_warning_when_numbers_match(self, caplog):
        """All SQL numbers present in Gemini response — no warning."""
        sql = "[RÉSULTAT SQL — CHIFFRES EXACTS]\nboule_1: 17 | boule_2: 28 | boule_3: 30\n[/RÉSULTAT SQL]"
        response = "Les numéros sont 17, 28 et 30."
        _check_sql_number_hallucination(sql, response, "T", "[LOTO]")
        assert "HALLUCINATION_RISK" not in caplog.text

    def test_warning_when_numbers_missing(self, caplog):
        """SQL numbers missing from Gemini response — warning logged."""
        import logging
        with caplog.at_level(logging.WARNING):
            sql = "[RÉSULTAT SQL — CHIFFRES EXACTS]\nboule_1: 17 | boule_2: 28 | boule_3: 30\n[/RÉSULTAT SQL]"
            response = "Les numéros sont 1, 8, 28."
            _check_sql_number_hallucination(sql, response, "T", "[LOTO]")
        assert "HALLUCINATION_RISK" in caplog.text
        assert "17" in caplog.text
        assert "30" in caplog.text

    def test_skips_non_sql_phases(self, caplog):
        """Phase G — no check performed. V99 F03: Phase 1 is now checked."""
        sql = "[RÉSULTAT SQL]\nboule_1: 17\n[/RÉSULTAT SQL]"
        _check_sql_number_hallucination(sql, "foo", "G", "[LOTO]")
        assert "HALLUCINATION_RISK" not in caplog.text

    def test_skips_empty_result(self, caplog):
        """'Aucun résultat' — no numbers to check."""
        sql = "[RÉSULTAT SQL]\nAucun résultat trouvé pour cette requête."
        _check_sql_number_hallucination(sql, "nothing found", "SQL", "[LOTO]")
        assert "HALLUCINATION_RISK" not in caplog.text

    def test_skips_when_no_enrichment(self, caplog):
        """No enrichment context — no check."""
        _check_sql_number_hallucination("", "some response", "T", "[LOTO]")
        _check_sql_number_hallucination(None, "some response", "T", "[LOTO]")
        assert "HALLUCINATION_RISK" not in caplog.text

    def test_phase_sql_also_checked(self, caplog):
        """Phase SQL is also checked (not just Phase T)."""
        import logging
        with caplog.at_level(logging.WARNING):
            sql = "[RÉSULTAT SQL — CHIFFRES EXACTS]\nfreq: 42\n[/RÉSULTAT SQL]"
            response = "La fréquence est de 99."
            _check_sql_number_hallucination(sql, response, "SQL", "[LOTO]")
        assert "HALLUCINATION_RISK" in caplog.text
        assert "42" in caplog.text


# ═══════════════════════════════════════════════════════════════════════
# 1.6.055 — 3a : extraction complète des tables, fail-closed
# ═══════════════════════════════════════════════════════════════════════

class TestTableExtraction155:

    @pytest.mark.parametrize("sql", [
        # virgules
        "SELECT * FROM tirages, chat_log",
        "SELECT * FROM tirages t, chat_log c",
        "SELECT * FROM chat_log, tirages",
        "SELECT * FROM `tirages`, `chat_log`",
        "SELECT * FROM tirages, (SELECT * FROM chat_log) x",
        # table entre parenthèses (contournait (?!\())
        "SELECT boule_1 FROM tirages UNION ALL SELECT * FROM (chat_log)",
        "SELECT * FROM ((chat_log))",
        # références schema.table
        "SELECT * FROM lotofrance.chat_log",
        "SELECT * FROM `lotofrance`.`chat_log`",
        "SELECT * FROM lotofrance_staging.tirages",
        "SELECT * FROM tirages, mysql.user",
        # JOIN variés
        "SELECT * FROM tirages t STRAIGHT_JOIN chat_log c",
        "SELECT * FROM tirages LEFT JOIN chat_log USING(id)",
        "SELECT * FROM tirages t LEFT OUTER JOIN chat_log c ON c.id = t.id",
        "SELECT * FROM tirages NATURAL JOIN chat_log",
        # instruction TABLE (MySQL 8) : lit une table sans FROM
        "SELECT boule_1 FROM tirages UNION ALL TABLE chat_log",
        # formes non reconnues → rejet
        "SELECT * FROM tirages USE INDEX (idx_date)",
        "SELECT (SELECT 1 FROM chat_log) FROM tirages",
    ])
    def test_rejects_hidden_or_unparseable_tables(self, sql):
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is False

    @pytest.mark.parametrize("sql", [
        "SELECT a.boule_1 FROM tirages t1, tirages t2 LIMIT 5",
        "SELECT num, COUNT(*) AS freq FROM (SELECT boule_1 AS num FROM tirages "
        "UNION ALL SELECT boule_2 FROM tirages) t GROUP BY num",
        "SELECT * FROM tirages WHERE jour_de_tirage = 'FROM chat_log'",
        "SELECT * FROM tirages WHERE YEAR(date_de_tirage) = EXTRACT(YEAR FROM CURDATE())",
        "SELECT * FROM tirages t JOIN tirages u ON u.date_de_tirage = t.date_de_tirage",
    ])
    def test_accepts_legitimate_forms(self, sql):
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is True

    def test_em_rejects_loto_table_hidden_after_comma(self):
        sql = "SELECT * FROM tirages_euromillions, tirages"
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_EM) is False


def _prompt_sql_corpus():
    """Exemples SELECT des 9 fichiers prompt_sql_generator*.txt (lignes + blocs multi-lignes indentés)."""
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "prompts"
    cases = []
    for path in sorted(root.rglob("prompt_sql_generator*.txt")):
        allowed = ALLOWED_TABLES_EM if "_em" in path.name else ALLOWED_TABLES_LOTO
        lines = path.read_text(encoding="utf-8").splitlines()
        i = 0
        while i < len(lines):
            line = lines[i]
            # 1.6.085 (PC-1) — un exemple peut commencer par une ou plusieurs parentheses ouvrantes
            if line.lstrip("(").startswith("SELECT"):
                cases.append((f"{path.relative_to(root)}:{i + 1}", line.strip(), allowed))
            elif line.lstrip().lstrip("(").startswith("SELECT") and line[:1].isspace():
                start, block = i, [line.strip()]
                while i + 1 < len(lines) and lines[i + 1][:1].isspace() and lines[i + 1].strip():
                    i += 1
                    block.append(lines[i].strip())
                cases.append((f"{path.relative_to(root)}:{start + 1}", "\n".join(block), allowed))
            i += 1
    return cases


_CORPUS = _prompt_sql_corpus()


class TestPromptSqlCorpus155:

    def test_corpus_loaded(self):
        assert len({c[0].split(":")[0] for c in _CORPUS}) == 9
        assert len(_CORPUS) >= 280

    @pytest.mark.parametrize("where,sql,allowed", _CORPUS, ids=[c[0] for c in _CORPUS])
    def test_prompt_example_still_accepted(self, where, sql, allowed):
        assert _validate_sql(sql, allowed_tables=allowed) is True, where

    def test_no_example_with_order_or_limit_before_union(self):
        """1.6.085 (PC-1) — aucun exemple ne place ORDER BY / LIMIT de niveau 0 avant un UNION de niveau 0."""
        from services.base_chat_sql import _validate_sql_reason
        bad = [c[0] for c in _CORPUS
               if _validate_sql_reason(c[1], allowed_tables=c[2]) == "SqlRejectedUnionOrder"]
        assert bad == []


# ═══════════════════════════════════════════════════════════════════════
# 1.6.055 — 3b : SQL généré refusé si pool lecture seule absent
# ═══════════════════════════════════════════════════════════════════════

class TestChatbotSqlNoFallback155:

    @pytest.mark.asyncio
    async def test_chatbot_sql_no_fallback_when_ro_missing(self):
        """_pool défini, _pool_readonly None → ReadonlyPoolUnavailable, pool principal jamais acquis."""
        import db_cloudsql
        main_pool = MagicMock()
        main_pool.acquire = MagicMock(side_effect=AssertionError("repli sur le pool principal interdit"))
        with patch.object(db_cloudsql, "_pool", main_pool), \
             patch.object(db_cloudsql, "_pool_readonly", None):
            with pytest.raises(db_cloudsql.ReadonlyPoolUnavailable):
                await _execute_safe_sql("SELECT 1 FROM tirages", allowed_tables=ALLOWED_TABLES_LOTO)
        main_pool.acquire.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("lang", ["fr", "en", "es", "pt", "de", "nl"])
    async def test_run_text_to_sql_ro_unavailable_6_langs(self, lang, caplog):
        import logging
        import db_cloudsql
        from services.base_chat_sql import _SQL_UNAVAILABLE_MESSAGES
        from services.chat_pipeline_shared import run_text_to_sql

        execute = AsyncMock(side_effect=db_cloudsql.ReadonlyPoolUnavailable("readonly pool unavailable"))
        with caplog.at_level(logging.ERROR):
            enrichment, sql_query, sql_status = await run_text_to_sql(
                message="combien de fois le 7 est sorti",
                http_client=MagicMock(), gem_api_key="fake", history=[],
                generate_sql_fn=AsyncMock(return_value="SELECT COUNT(*) FROM tirages"),
                validate_sql_fn=lambda s: True, ensure_limit_fn=lambda s: s,
                execute_sql_fn=execute, format_result_fn=MagicMock(),
                max_per_session=10, log_prefix="[TEST]", force_sql=True,
                has_data_signal_fn=lambda m: True,
                continuation_mode=False, enrichment_context=None, lang=lang,
            )
        assert sql_status == "ERROR"
        assert enrichment.endswith(_SQL_UNAVAILABLE_MESSAGES[lang])
        assert "AUCUN chiffre" in enrichment
        assert "RO_UNAVAILABLE" in caplog.text

    def test_unavailable_messages_6_langs_distinct(self):
        from services.base_chat_sql import _SQL_UNAVAILABLE_MESSAGES
        assert set(_SQL_UNAVAILABLE_MESSAGES) == {"fr", "en", "es", "pt", "de", "nl"}
        assert len(set(_SQL_UNAVAILABLE_MESSAGES.values())) == 6
