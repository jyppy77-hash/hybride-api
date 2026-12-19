"""
Lot 1.6.085 — Text-to-SQL : validateur (PC-1, PC-6 partiel), _ensure_limit (PC-3), causes error_detail (PC-5),
garde après NO_SQL / REJECTED (PC-4), prompts SQL (PA-1, PA-3), prompts de chat (PA-6), version.
Phrases et requêtes 100 % synthétiques. Aucun appel réseau, aucune base.
"""

import contextlib
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from services.base_chat_sql import (
    ALLOWED_TABLES_EM, ALLOWED_TABLES_LOTO,
    _SQL_NODATA_GUARD_PREFIX, _SQL_NODATA_GUARDS,
    _ensure_limit, _guard_non_sql, _validate_sql, _validate_sql_reason,
)

try:
    from tests.test_lot_phase_p import (
        _COMBO_UNAVAILABLE_MESSAGES, GEN_FORCED_MSGS, TRIPLET_MSGS, _gen_patches, _loto_ctx, _loto_patches,
    )
except ImportError:  # pragma: no cover — tests/ sans __init__
    from test_lot_phase_p import (  # type: ignore
        _COMBO_UNAVAILABLE_MESSAGES, GEN_FORCED_MSGS, TRIPLET_MSGS, _gen_patches, _loto_ctx, _loto_patches,
    )

LANGS = ["fr", "en", "es", "pt", "de", "nl"]
ROOT = Path(__file__).resolve().parent.parent
PROMPTS = ROOT / "prompts"
SQL_SERVED = [PROMPTS / "chatbot" / "prompt_sql_generator.txt"] + [
    PROMPTS / "em" / lg / "prompt_sql_generator_em.txt" for lg in LANGS]
SQL_LEGACY = [PROMPTS / "chatbot" / "prompt_sql_generator_em.txt",
              PROMPTS / "chatbot" / "prompt_sql_generator_em_en.txt"]
CHAT_SERVED = [PROMPTS / "chatbot" / "prompt_hybride.txt"] + [
    PROMPTS / "em" / lg / "prompt_hybride_em.txt" for lg in LANGS]

T = "tirages_euromillions"
COLS = "date_de_tirage, boule_1, boule_2, boule_3, boule_4, boule_5, etoile_1, etoile_2"
B7 = "(boule_1 = 7 OR boule_2 = 7 OR boule_3 = 7 OR boule_4 = 7 OR boule_5 = 7)"
B12 = "(boule_1 = 12 OR boule_2 = 12 OR boule_3 = 12 OR boule_4 = 12 OR boule_5 = 12)"

Q1 = (f"SELECT {COLS} FROM {T} WHERE {B7} ORDER BY date_de_tirage DESC LIMIT 20 "
      f"UNION ALL SELECT {COLS} FROM {T} WHERE {B12} ORDER BY date_de_tirage DESC LIMIT 20")
Q1B = Q1.replace(" UNION ALL", "\nUNION ALL")
Q2 = (f"(SELECT {COLS} FROM {T} WHERE {B7} ORDER BY date_de_tirage DESC LIMIT 20) "
      f"UNION ALL (SELECT {COLS} FROM {T} WHERE {B12} ORDER BY date_de_tirage DESC LIMIT 20)")
Q2C = (f"(SELECT 7 AS num, date_de_tirage FROM {T} WHERE {B7} ORDER BY date_de_tirage DESC LIMIT 20) "
       f"UNION ALL (SELECT 12, date_de_tirage FROM {T} WHERE {B12} ORDER BY date_de_tirage DESC LIMIT 20)")
P2X = ("SELECT SUM(CASE WHEN num%2=0 THEN 1 ELSE 0 END) AS pairs, SUM(CASE WHEN num%2=1 THEN 1 ELSE 0 END) AS impairs "
       "FROM ((SELECT boule_1 AS num FROM tirages ORDER BY date_de_tirage DESC LIMIT 200) "
       "UNION ALL (SELECT boule_2 FROM tirages ORDER BY date_de_tirage DESC LIMIT 200) "
       "UNION ALL (SELECT boule_3 FROM tirages ORDER BY date_de_tirage DESC LIMIT 200) "
       "UNION ALL (SELECT boule_4 FROM tirages ORDER BY date_de_tirage DESC LIMIT 200) "
       "UNION ALL (SELECT boule_5 FROM tirages ORDER BY date_de_tirage DESC LIMIT 200)) t")
P2W = (f"SELECT {COLS} FROM {T} WHERE {B7} ORDER BY date_de_tirage DESC LIMIT 20 "
       f"UNION ALL SELECT {COLS} FROM {T} WHERE (boule_1 = 12 OR boule_2")
WITH_SQL = "WITH t AS (SELECT boule_1 FROM tirages) SELECT * FROM t"
BARE_UNION = "SELECT boule_1 FROM tirages UNION SELECT boule_2 FROM tirages"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# ═══════════════════════════════════════════════════════════════════════
# PC-3 — _ensure_limit au niveau 0 seulement
# ═══════════════════════════════════════════════════════════════════════

class TestEnsureLimitTopLevel:

    def test_p2x_subqueries_untouched(self):
        out = _ensure_limit(P2X)
        assert out == P2X + " LIMIT 20"
        assert out.count("LIMIT 200") == 5

    def test_head_limit_50_capped(self):
        assert _ensure_limit("SELECT * FROM tirages LIMIT 50") == "SELECT * FROM tirages LIMIT 20"

    def test_offset_count_form(self):
        assert _ensure_limit("SELECT * FROM tirages LIMIT 100, 500") == "SELECT * FROM tirages LIMIT 100, 20"

    def test_offset_keyword(self):
        assert _ensure_limit("SELECT * FROM tirages LIMIT 50 OFFSET 10") == "SELECT * FROM tirages LIMIT 20 OFFSET 10"

    def test_small_limit_kept(self):
        sql = "SELECT * FROM tirages ORDER BY date_de_tirage DESC LIMIT 5"
        assert _ensure_limit(sql) == sql

    def test_idempotent_with_subquery(self):
        once = _ensure_limit(P2X)
        assert _ensure_limit(once) == once
        sql = "SELECT * FROM (SELECT * FROM tirages LIMIT 300) t LIMIT 40"
        once = _ensure_limit(sql)
        assert once == "SELECT * FROM (SELECT * FROM tirages LIMIT 300) t LIMIT 20"
        assert _ensure_limit(once) == once

    def test_union_of_parenthesized_branches(self):
        assert _ensure_limit(Q2) == Q2 + " LIMIT 20"
        with_tail = Q2 + " ORDER BY date_de_tirage DESC LIMIT 40"
        assert _ensure_limit(with_tail) == Q2 + " ORDER BY date_de_tirage DESC LIMIT 20"

    def test_literal_not_a_clause(self):
        sql = "SELECT 'x LIMIT 99' AS s FROM tirages LIMIT 30"
        assert _ensure_limit(sql) == "SELECT 'x LIMIT 99' AS s FROM tirages LIMIT 20"


# ═══════════════════════════════════════════════════════════════════════
# PC-1 / PC-6 — validateur
# ═══════════════════════════════════════════════════════════════════════

class TestValidatorShapes:

    @pytest.mark.parametrize("sql", [Q1, Q1B])
    def test_1064_form_rejected(self, sql):
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_EM) is False
        assert _validate_sql_reason(sql, allowed_tables=ALLOWED_TABLES_EM) == "SqlRejectedUnionOrder"

    @pytest.mark.parametrize("sql", [Q2, Q2C])
    def test_parenthesized_union_accepted(self, sql):
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_EM) is True

    def test_parenthesized_union_tail_accepted(self):
        sql = Q2 + " ORDER BY date_de_tirage DESC LIMIT 20"
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_EM) is True

    def test_p2x_still_accepted(self):
        assert _validate_sql(P2X, allowed_tables=ALLOWED_TABLES_LOTO) is True

    def test_with_rejected_by_validator_and_guard(self):
        assert _validate_sql(WITH_SQL, allowed_tables=ALLOWED_TABLES_LOTO) is False
        assert _guard_non_sql(WITH_SQL, "TEST") == "NO_SQL"
        assert _guard_non_sql("(WITH t AS (SELECT 1) SELECT * FROM t)", "TEST") == "NO_SQL"

    def test_guard_lets_parenthesized_select_through(self):
        assert _guard_non_sql(Q2, "TEST") == Q2
        assert _guard_non_sql("((SELECT 1 FROM tirages))", "TEST") == "((SELECT 1 FROM tirages))"
        assert _guard_non_sql("NO_SQL", "TEST") == "NO_SQL"

    def test_bare_union_rejected(self):
        assert _validate_sql(BARE_UNION, allowed_tables=ALLOWED_TABLES_LOTO) is False
        assert _validate_sql("(" + BARE_UNION.replace(" UNION ", ") UNION (") + ")",
                             allowed_tables=ALLOWED_TABLES_LOTO) is False

    @pytest.mark.parametrize("sql,cause", [
        ("(SELECT * FROM chat_log)", "SqlRejectedTable"),
        ("(SELECT boule_1 FROM tirages) UNION ALL (SELECT question FROM chat_log)", "SqlRejectedTable"),
        ("((SELECT boule_1 FROM tirages_euromillions))", "SqlRejectedTable"),
        ("(SELECT 1 FROM tirages); DROP TABLE tirages", "SqlRejectedForbidden"),
        ("(SELECT SLEEP(5) FROM tirages)", "SqlRejectedForbidden"),
        ("(SELECT 1 FROM tirages) -- x", "SqlRejectedForbidden"),
        ("(SELECT 1 FROM mysql.user)", "SqlRejectedForbidden"),
        ("(SELECT 1 FROM lotofrance.tirages)", "SqlRejectedTable"),
        ("(TABLE tirages)", "SqlRejectedOther"),
        ("(SELECT 1 FROM tirages) UNION ALL TABLE chat_log", "SqlRejectedTable"),
    ])
    def test_security_with_parenthesized_head(self, sql, cause):
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is False
        assert _validate_sql_reason(sql, allowed_tables=ALLOWED_TABLES_LOTO) == cause

    def test_truncated_rejected_paren(self):
        assert _validate_sql(P2W, allowed_tables=ALLOWED_TABLES_EM) is False
        assert _validate_sql_reason(P2W, allowed_tables=ALLOWED_TABLES_EM) == "SqlRejectedParen"

    @pytest.mark.parametrize("sql", [
        "SELECT COUNT(*) FROM tirages WHERE jour_de_tirage = 'LUNDI ('",
        "SELECT COUNT(*) FROM tirages WHERE jour_de_tirage <> ')'",
        "SELECT '(((' AS a, \")\" AS b FROM tirages",
    ])
    def test_parens_in_literals_ignored(self, sql):
        assert _validate_sql(sql, allowed_tables=ALLOWED_TABLES_LOTO) is True

    def test_unbalanced_closing_rejected(self):
        sql = "SELECT COUNT(*)) FROM tirages"
        assert _validate_sql_reason(sql, allowed_tables=ALLOWED_TABLES_LOTO) == "SqlRejectedParen"


# ═══════════════════════════════════════════════════════════════════════
# PC-5 — causes (error_detail), préséance inchangée
# ═══════════════════════════════════════════════════════════════════════

class TestRejectCauses:

    @pytest.mark.parametrize("sql,cause", [
        ("", "SqlRejectedLength"),
        ("SELECT 1 FROM tirages WHERE boule_1 = 1" + " OR boule_1 = 1" * 80, "SqlRejectedLength"),
        ("SELECT 1 FROM tirages\nSELECT 2 FROM tirages", "SqlRejectedMultiline"),
        ("SELECT 1 FROM tirages; SELECT 2 FROM tirages", "SqlRejectedForbidden"),
        (BARE_UNION, "SqlRejectedForbidden"),
        (P2W, "SqlRejectedParen"),
        (Q1, "SqlRejectedUnionOrder"),
        ("SELECT * FROM chat_log", "SqlRejectedTable"),
        (WITH_SQL, "SqlRejectedOther"),
        ("SELECT 1 FROM tirages WHERE " + " OR ".join(["boule_1 IN (SELECT 1)"] * 10), "SqlRejectedOther"),
    ])
    def test_each_cause_reached(self, sql, cause):
        allowed = ALLOWED_TABLES_EM if T in sql else ALLOWED_TABLES_LOTO
        assert _validate_sql_reason(sql, allowed_tables=allowed) == cause
        assert _validate_sql(sql, allowed_tables=allowed) is False

    def test_valid_has_no_cause(self):
        assert _validate_sql_reason("SELECT COUNT(*) FROM tirages", allowed_tables=ALLOWED_TABLES_LOTO) is None

    def test_guard_sets_coerced_cause(self):
        box = {}
        assert _guard_non_sql("Voici la réponse.", "TEST", box) == "NO_SQL"
        assert box == {"cause": "SqlNoSqlCoerced"}

    def test_literal_no_sql_has_no_cause(self):
        box = {}
        assert _guard_non_sql("NO_SQL", "TEST", box, ALLOWED_TABLES_LOTO) == "NO_SQL"
        assert box == {}

    def test_guard_sets_reject_cause_only_when_invalid(self):
        box = {}
        _guard_non_sql(Q1, "TEST", box, ALLOWED_TABLES_EM)
        assert box == {"reject_cause": "SqlRejectedUnionOrder"}
        box = {}
        _guard_non_sql(Q2, "TEST", box, ALLOWED_TABLES_EM)
        assert box == {}

    @pytest.mark.asyncio
    async def test_generate_sql_loto_reject_cause(self, mock_vertex_client):
        box = {}
        with mock_vertex_client() as vc, patch("services.chat_sql.load_prompt", return_value="prompt"):
            vc.set_response(text="SELECT * FROM chat_log")
            from services.chat_sql import _generate_sql
            out = await _generate_sql("q", MagicMock(), "k", failure_box=box)
        assert out == "SELECT * FROM chat_log"
        assert box == {"reject_cause": "SqlRejectedTable"}

    @pytest.mark.asyncio
    async def test_generate_sql_em_coerced_and_reject(self, mock_vertex_client):
        from services.chat_sql_em import _generate_sql_em
        box = {}
        with mock_vertex_client() as vc, patch("services.chat_sql_em.load_prompt_em", return_value="prompt"):
            vc.set_response(text="Je ne sais pas.")
            out = await _generate_sql_em("q", MagicMock(), "k", lang="en", failure_box=box)
        assert out == "NO_SQL" and box == {"cause": "SqlNoSqlCoerced"}
        box = {}
        with mock_vertex_client() as vc, patch("services.chat_sql_em.load_prompt_em", return_value="prompt"):
            vc.set_response(text="SELECT * FROM tirages")  # table Loto sur le module EM
            out = await _generate_sql_em("q", MagicMock(), "k", lang="en", failure_box=box)
        assert box == {"reject_cause": "SqlRejectedTable"}

    @pytest.mark.asyncio
    async def test_pipeline_rejected_reads_cause(self):
        async def gen(sql_input, http_client, key, **kw):
            kw["failure_box"]["reject_cause"] = "SqlRejectedUnionOrder"
            return Q1
        box = {}
        _, query, status = await _rts(gen, box=box, validate=lambda s: _validate_sql(
            s, allowed_tables=ALLOWED_TABLES_EM))
        assert status == "REJECTED" and query == Q1
        assert box["cause"] == "SqlRejectedUnionOrder"

    @pytest.mark.asyncio
    async def test_pipeline_rejected_fallback_other(self):
        box = {}
        _, _, status = await _rts(AsyncMock(return_value="SELECT * FROM chat_log"), box=box)
        assert status == "REJECTED"
        assert box["cause"] == "SqlRejectedOther"

    @pytest.mark.asyncio
    async def test_pipeline_ok_ignores_reject_cause_key(self):
        box = {}
        _, _, status = await _rts(AsyncMock(return_value="SELECT 1 FROM tirages"), box=box,
                                  execute=AsyncMock(return_value=[{"n": 1}]))
        assert status == "OK" and "cause" not in box

    def test_log_from_meta_precedence_unchanged(self):
        from services import chat_pipeline_gemini as cpg
        meta = {"t0": 0.0, "lang": "fr", "sql_status": "REJECTED", "sql_error_cause": "SqlRejectedTable"}
        with patch.object(cpg, "log_chat_exchange") as lce:
            cpg.log_from_meta(meta, "loto", "fr", "q", is_error=True, error_detail="StreamTimeout")
            assert lce.call_args.kwargs["error_detail"] == "StreamTimeout"
            assert lce.call_args.kwargs["is_error"] is True
            cpg.log_from_meta(meta, "loto", "fr", "q", tag_leak=True)
            assert lce.call_args.kwargs["error_detail"] == "SqlRejectedTable"
            assert lce.call_args.kwargs["is_error"] is False
            cpg.log_from_meta(dict(meta, sql_error_cause=None), "loto", "fr", "q", tag_leak=True)
            assert lce.call_args.kwargs["error_detail"] == "TagLeak"

    def test_cause_names_fit_error_detail_column(self):
        for name in ("SqlNoSqlCoerced", "SqlRejectedLength", "SqlRejectedMultiline", "SqlRejectedForbidden",
                     "SqlRejectedParen", "SqlRejectedUnionOrder", "SqlRejectedTable", "SqlRejectedOther"):
            assert len(name) <= 255


# ═══════════════════════════════════════════════════════════════════════
# PC-4 — garde après NO_SQL / REJECTED
# ═══════════════════════════════════════════════════════════════════════

async def _rts(generate, *, box=None, validate=None, execute=None, lang="fr", data_signal=True,
               force_sql=False, history=None):
    from services.chat_pipeline_shared import run_text_to_sql
    gen = generate if callable(generate) else AsyncMock(return_value=generate)
    return await run_text_to_sql(
        message="combien de fois le 7 est sorti", http_client=MagicMock(), gem_api_key="k",
        history=history or [], generate_sql_fn=gen,
        validate_sql_fn=validate or (lambda s: _validate_sql(s, allowed_tables=ALLOWED_TABLES_LOTO)),
        ensure_limit_fn=_ensure_limit, execute_sql_fn=execute or AsyncMock(return_value=[]),
        format_result_fn=lambda rows: "[RÉSULTAT SQL — CHIFFRES EXACTS, NE PAS MODIFIER]\nn: 1",
        max_per_session=10, log_prefix="[TEST]", force_sql=force_sql,
        has_data_signal_fn=lambda m: data_signal, continuation_mode=False, enrichment_context="",
        lang=lang, failure_box=box if box is not None else {},
    )


class TestNoDataGuard:

    def test_guards_6_langs_shape(self):
        assert set(_SQL_NODATA_GUARDS) == set(LANGS)
        assert len(set(_SQL_NODATA_GUARDS.values())) == 6
        for g in _SQL_NODATA_GUARDS.values():
            assert g.startswith(_SQL_NODATA_GUARD_PREFIX) and g.endswith("]")
            assert g.count("[") == 1 and g.count("]") == 1
            assert "[RÉSULTAT SQL]" not in g
            assert not re.search(r"\d", g)

    def test_guard_doctrine(self):
        for g in _SQL_NODATA_GUARDS.values():
            low = g.lower()
            for bad in ("oracle", "prédi", "predic", "meilleur", "best number", "pondér", "weight"):
                assert bad not in low

    @pytest.mark.asyncio
    @pytest.mark.parametrize("lang", LANGS)
    async def test_no_sql_guard(self, lang):
        enr, _, status = await _rts("NO_SQL", lang=lang)
        assert status == "NO_SQL" and enr == _SQL_NODATA_GUARDS[lang]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("lang", LANGS)
    async def test_rejected_guard(self, lang):
        enr, _, status = await _rts(Q1, lang=lang, validate=lambda s: _validate_sql(
            s, allowed_tables=ALLOWED_TABLES_EM))
        assert status == "REJECTED" and enr == _SQL_NODATA_GUARDS[lang]

    @pytest.mark.asyncio
    async def test_unknown_lang_falls_back_en(self):
        enr, _, _ = await _rts("NO_SQL", lang="it")
        assert enr == _SQL_NODATA_GUARDS["en"]

    @pytest.mark.asyncio
    async def test_no_signal_nothing(self):
        enr, query, status = await _rts("NO_SQL", data_signal=False)
        assert (enr, query, status) == ("", None, "N/A")

    @pytest.mark.asyncio
    async def test_empty_unchanged(self):
        enr, _, status = await _rts("SELECT 1 FROM tirages", execute=AsyncMock(return_value=[]))
        assert status == "EMPTY" and "Aucun résultat" in enr

    @pytest.mark.asyncio
    async def test_guard_not_counted_by_session_limit(self):
        history = [SimpleNamespace(role="assistant", content=_SQL_NODATA_GUARDS["fr"])] * 12
        enr, _, status = await _rts("NO_SQL", history=history)
        assert status == "NO_SQL" and enr == _SQL_NODATA_GUARDS["fr"]

    def test_guard_removed_by_output_filters(self):
        from services.base_chat_utils import _INTERNAL_TAGS_PATTERNS
        for g in _SQL_NODATA_GUARDS.values():
            text = "Avant. " + g + " Après."
            for pat in _INTERNAL_TAGS_PATTERNS:
                text = re.sub(pat, "", text)
            assert text == "Avant.  Après."

    @pytest.mark.asyncio
    @pytest.mark.parametrize("lang", LANGS)
    async def test_p_exact_guard_preserved(self, lang):
        with contextlib.ExitStack() as stack:
            _loto_patches(stack)
            stack.enter_context(patch(
                "services.chat_pipeline._generate_sql", new_callable=AsyncMock, return_value="NO_SQL"))
            _, ctx = await _loto_ctx(TRIPLET_MSGS[lang], lang)
        meta = ctx["_chat_meta"]
        assert meta["sql_status"] == "NO_SQL"
        assert meta["enrichment_context"].startswith("[RÉSULTAT SQL — INDISPONIBLE]")
        assert _COMBO_UNAVAILABLE_MESSAGES[lang] in meta["enrichment_context"]
        assert _SQL_NODATA_GUARDS[lang] not in meta["enrichment_context"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("lang", LANGS)
    async def test_grid_fallback_preserved(self, lang):
        with contextlib.ExitStack() as stack:
            _loto_patches(stack)
            _gen_patches(stack, "loto")
            stack.enter_context(patch(
                "services.chat_pipeline._generate_sql", new_callable=AsyncMock, return_value="NO_SQL"))
            _, ctx = await _loto_ctx(GEN_FORCED_MSGS[lang], lang)
        enr = ctx["_chat_meta"]["enrichment_context"]
        assert "[GRILLE GÉNÉRÉE PAR HYBRIDE]" in enr
        assert _SQL_NODATA_GUARD_PREFIX not in enr


# ═══════════════════════════════════════════════════════════════════════
# Phase A bis (point 1) — tête SELECT : casse et espaces comme avant le patch
# ═══════════════════════════════════════════════════════════════════════

_LOWER = "select boule_1, boule_2 from tirages order by date_de_tirage desc limit 5"
_SPACED = "  SELECT boule_1 FROM tirages ORDER BY date_de_tirage DESC LIMIT 5"


def _old_guard_rejects(text: str) -> bool:
    """Expression du garde à cba772b (avant 1.6.085)."""
    return bool(text) and text.upper() != "NO_SQL" and not text.upper().startswith("SELECT")


class TestSelectHeadCaseAndSpaces:

    def test_regex_is_case_insensitive(self):
        from services.base_chat_sql import _SELECT_START_RE
        assert _SELECT_START_RE.flags & re.IGNORECASE
        assert _SELECT_START_RE.match("select 1") and _SELECT_START_RE.match("SeLeCt 1")

    @pytest.mark.parametrize("allowed,sql", [
        (ALLOWED_TABLES_LOTO, _LOWER),
        (ALLOWED_TABLES_EM, _LOWER.replace("from tirages", f"from {T}")),
        (ALLOWED_TABLES_LOTO, _LOWER.replace("select", "Select", 1)),
    ], ids=["loto-lower", "em-lower", "loto-mixed"])
    def test_lowercase_select_passes_guard_and_validator(self, allowed, sql):
        box = {}
        assert _guard_non_sql(sql, "T", box, allowed) == sql
        assert box == {}
        assert _validate_sql(sql, allowed_tables=allowed) is True
        assert _validate_sql_reason(sql, allowed_tables=allowed) is None

    def test_leading_spaces_production_path(self):
        """La sortie Gemini passe par _clean_gemini_sql (strip) avant le garde : comme avant le patch."""
        from services.base_chat_sql import _clean_gemini_sql
        cleaned = _clean_gemini_sql(_SPACED)
        assert cleaned == _SPACED.strip()
        box = {}
        assert _guard_non_sql(cleaned, "T", box, ALLOWED_TABLES_LOTO) == cleaned
        assert box == {}
        assert _validate_sql(_SPACED, allowed_tables=ALLOWED_TABLES_LOTO) is True  # strip() du validateur

    @pytest.mark.parametrize("text", [
        _LOWER, _SPACED.strip(), "Select 1 from tirages", "SELECT * FROM tirages LIMIT 3",
        "NO_SQL", "no_sql", "Je ne peux pas répondre à cette question.", WITH_SQL, "",
    ])
    def test_guard_decision_same_as_before(self, text):
        """Sur une sortie nettoyée sans parenthèse en tête (D4), la décision du garde est celle de cba772b."""
        coerced = _guard_non_sql(text, "T") == "NO_SQL" and text.upper() != "NO_SQL"
        assert coerced == _old_guard_rejects(text)

    def test_word_boundary_hardening(self):
        """Seule différence hors D4 : « selection… » (pas un mot SELECT) → NO_SQL ; avant : passé au validateur,
        puis REJECTED. Durcissement sur du texte non SQL, aucun SQL valide refusé."""
        box = {}
        assert _guard_non_sql("selection du jour", "T", box, ALLOWED_TABLES_LOTO) == "NO_SQL"
        assert box == {"cause": "SqlNoSqlCoerced"}
        assert _old_guard_rejects("selection du jour") is False
        assert _validate_sql("selection du jour", allowed_tables=ALLOWED_TABLES_LOTO) is False


# ═══════════════════════════════════════════════════════════════════════
# PA-1 / PA-3 — prompts SQL ; alignement des 7 prompts servis
# ═══════════════════════════════════════════════════════════════════════

# Phase A bis (point 2) — modèle réparti : 10 lignes par branche, 20 au total
_UNION_MARK = "((SELECT … LIMIT 10) UNION ALL (SELECT … LIMIT 10)) t ORDER BY … LIMIT 20"
_PA1_SPLIT = {
    "chatbot/prompt_sql_generator.txt": "- Le résultat final est limité à 20 lignes : avec 2 numéros, 10 par branche.",
    "em/fr/prompt_sql_generator_em.txt": "- Le résultat final est limité à 20 lignes : avec 2 numéros, 10 par branche.",
    "em/en/prompt_sql_generator_em.txt": "- The final result is limited to 20 rows: with 2 numbers, 10 per branch.",
    "em/es/prompt_sql_generator_em.txt": "- El resultado final está limitado a 20 filas: con 2 números, 10 por rama.",
    "em/pt/prompt_sql_generator_em.txt": "- O resultado final está limitado a 20 linhas: com 2 números, 10 por ramo.",
    "em/de/prompt_sql_generator_em.txt": "- Das Endergebnis ist auf 20 Zeilen begrenzt: bei 2 Zahlen 10 pro Zweig.",
    "em/nl/prompt_sql_generator_em.txt": "- Het eindresultaat is beperkt tot 20 rijen: bij 2 nummers 10 per tak.",
}
# Phase A bis (point 5) — préfixe de question de chaque prompt (celui de ses exemples existants)
_Q_PREFIX = {"chatbot/prompt_sql_generator.txt": "Q:", "em/fr/prompt_sql_generator_em.txt": "Q:",
             "em/en/prompt_sql_generator_em.txt": "Q:", "em/es/prompt_sql_generator_em.txt": "P:",
             "em/pt/prompt_sql_generator_em.txt": "P:", "em/de/prompt_sql_generator_em.txt": "F:",
             "em/nl/prompt_sql_generator_em.txt": "V:"}


def _rel(path: Path) -> str:
    return str(path.relative_to(PROMPTS)).replace("\\", "/")


def _sql_lines(path: Path) -> list[str]:
    return [ln for ln in _read(path).splitlines() if ln.lstrip("(").startswith("SELECT")]


def _union_example(path: Path) -> str:
    found = [ln for ln in _sql_lines(path) if "FROM ((SELECT 7 AS num" in ln]
    assert len(found) == 1, path
    return found[0]


class TestSqlPrompts:

    @pytest.mark.parametrize("path", SQL_SERVED, ids=lambda p: str(p.relative_to(PROMPTS)))
    def test_union_rule_and_example(self, path):
        text = _read(path)
        assert text.count(_UNION_MARK) == 1
        ex = _union_example(path)
        assert ex.startswith("SELECT ")
        assert len(ex) <= 1000 and ex.upper().count("SELECT") <= 10
        allowed = ALLOWED_TABLES_LOTO if path.name == "prompt_sql_generator.txt" else ALLOWED_TABLES_EM
        assert _validate_sql(ex, allowed_tables=allowed) is True
        assert "(SELECT date_de_tirage)" not in text
        assert "LIMIT 20) UNION ALL (SELECT … LIMIT 20)" not in text  # ancien modèle (1 seul numéro gardé)

    @pytest.mark.parametrize("path", SQL_SERVED, ids=lambda p: str(p.relative_to(PROMPTS)))
    def test_union_rule_split_sentence(self, path):
        """Phase A bis (point 2) — phrase « 20 lignes : avec 2 numéros, 10 par branche » juste après le modèle."""
        lines = _read(path).splitlines()
        i = next(k for k, ln in enumerate(lines) if _UNION_MARK in ln)
        assert lines[i + 1] == _PA1_SPLIT[_rel(path)]
        assert lines[i + 2].startswith(_Q_PREFIX[_rel(path)] + " ")
        assert lines[i + 3] == _union_example(path)

    @pytest.mark.parametrize("path", SQL_SERVED, ids=lambda p: str(p.relative_to(PROMPTS)))
    def test_question_prefix_matches_existing_examples(self, path):
        """Phase A bis (point 5) — le préfixe de l'exemple UNION est celui des exemples existants du fichier."""
        prefix = _Q_PREFIX[_rel(path)]
        lines = _read(path).splitlines()
        assert sum(ln.startswith(prefix + " ") for ln in lines) >= 10

    @pytest.mark.parametrize("path", SQL_SERVED, ids=lambda p: str(p.relative_to(PROMPTS)))
    def test_absolute_rule_kept(self, path):
        text = _read(path)
        assert "NO_SQL" in text
        assert re.search(r"RÈGLE ABSOLUE|ABSOLUTE RULE|REGLA ABSOLUTA|REGRA ABSOLUTA|ABSOLUTE REGEL", text)

    @pytest.mark.parametrize("path", SQL_SERVED + SQL_LEGACY, ids=lambda p: str(p.relative_to(PROMPTS)))
    def test_mysql_84(self, path):
        text = _read(path)
        assert "MySQL 8.4" in text
        assert "MySQL 8.0" not in text

    def test_loto_dated_facts_removed(self):
        text = _read(SQL_SERVED[0])
        for bad in ("2019", "novembre", "24 tirages", "104 fois", "1 000 tirages", "BASE PARTIELLE"):
            assert bad not in text, bad
        assert "des 7 dernières années uniquement (historique glissant)" in text  # phrase EM FR
        # Phase A bis (point 4) — exemple d'historique neutre (aucune affirmation sans donnée)
        assert 'model="Je peux te montrer ses dernières sorties. Tu veux que je détaille ?"' in text
        assert "Il sort régulièrement" not in text

    def test_alignment_em_six_union_block(self):
        """Bloc 1.6.085 identique (SQL) dans les 6 EM : la règle UNION suit « MySQL 8.4 » + ligne suivante.
        (L'alignement complet des exemples EM n'existe pas avant 1.6.085 : hors périmètre, rapport phase A.)"""
        ref = _union_example(SQL_SERVED[1])
        for path in SQL_SERVED[2:]:
            assert _union_example(path) == ref, path
            lines = _read(path).splitlines()
            i = next(k for k, ln in enumerate(lines) if "MySQL 8.4" in ln)
            assert lines[i + 2] == "" and _UNION_MARK in lines[i + 5] and lines[i + 8] == ref, path

    def test_alignment_loto_em_union_example(self):
        loto = _union_example(SQL_SERVED[0])
        em = _union_example(SQL_SERVED[1])
        assert loto.replace("numero_chance", "etoile_1, etoile_2").replace(
            "FROM tirages ", f"FROM {T} ") == em


# ═══════════════════════════════════════════════════════════════════════
# PA-6 — repli des prompts de chat étendu aux statistiques
# ═══════════════════════════════════════════════════════════════════════

# Phase A bis (point 3) — règle générique (« bloc de données entre crochets »), balises en exemples
_EX = "[RÉSULTAT SQL], [RÉSULTAT TIRAGE], [DONNÉES TEMPS RÉEL…]"
_PA6_FR = f"Sans bloc de données entre crochets fourni pour la question posée (par exemple {_EX}),"
_PA6 = {
    "chatbot/prompt_hybride.txt": _PA6_FR,
    "em/fr/prompt_hybride_em.txt": _PA6_FR,
    "em/en/prompt_hybride_em.txt": f"Without a bracketed data block provided for the question asked (for example {_EX}),",
    "em/es/prompt_hybride_em.txt": ("Sin un bloque de datos entre corchetes proporcionado para la pregunta planteada "
                                    f"(por ejemplo {_EX}),"),
    "em/pt/prompt_hybride_em.txt": ("Sem um bloco de dados entre parênteses retos fornecido para a pergunta feita "
                                    f"(por exemplo {_EX}),"),
    "em/de/prompt_hybride_em.txt": ("Ohne einen für die gestellte Frage bereitgestellten Datenblock in eckigen Klammern "
                                    f"(zum Beispiel {_EX})"),
    "em/nl/prompt_hybride_em.txt": ("Zonder een voor de gestelde vraag aangeleverd gegevensblok tussen vierkante haken "
                                    f"(bijvoorbeeld {_EX})"),
}
_PA6_LINE2 = {
    "chatbot/prompt_hybride.txt": "ne donne aucune fréquence, aucun écart, aucune comparaison chiffrée.",
    "em/fr/prompt_hybride_em.txt": "ne donne aucune fréquence, aucun écart, aucune comparaison chiffrée.",
    "em/en/prompt_hybride_em.txt": "give no frequency, no gap and no numerical comparison.",
    "em/es/prompt_hybride_em.txt": "no des ninguna frecuencia, ningún intervalo ni ninguna comparación con cifras.",
    "em/pt/prompt_hybride_em.txt": "não dês nenhuma frequência, nenhum intervalo nem nenhuma comparação com números.",
    "em/de/prompt_hybride_em.txt": "nennst du keine Häufigkeit, keinen Abstand und keinen Zahlenvergleich.",
    "em/nl/prompt_hybride_em.txt": "geef je geen frequentie, geen tussenpoos en geen vergelijking in cijfers.",
}


class TestChatPrompts:

    @pytest.mark.parametrize("rel", sorted(_PA6))
    def test_fallback_rule_present_once(self, rel):
        lines = _read(PROMPTS / rel).splitlines()
        idx = [i for i, ln in enumerate(lines) if ln == _PA6[rel]]
        assert len(idx) == 1
        # dans le bloc [DONNÉES TIRAGES — RÈGLE ABSOLUE] (ligne d'en-tête juste au-dessus)
        assert lines[idx[0] - 1].startswith("[") and "—" in lines[idx[0] - 1]
        assert not re.search(r"\d", lines[idx[0]] + lines[idx[0] + 1])
        assert lines[idx[0] + 1] == _PA6_LINE2[rel]  # 2e ligne inchangée depuis la phase A

    def test_seven_chat_prompts_covered(self):
        assert sorted(str(p.relative_to(PROMPTS)).replace("\\", "/") for p in CHAT_SERVED) == sorted(_PA6)


# ═══════════════════════════════════════════════════════════════════════
# Version
# ═══════════════════════════════════════════════════════════════════════

def test_version_exact():
    """Phase A bis (point 6) — version épinglée pour le lot en cours (date revue au prompt B)."""
    from config.version import APP_VERSION, VERSION_DATE
    # 1.6.086 : version en plancher (comme les tests des lots precedents)
    assert tuple(int(p) for p in APP_VERSION.split(".")) >= (1, 6, 85)
    assert VERSION_DATE >= "2026-12-18"
