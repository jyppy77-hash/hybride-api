"""
Lot 1.6.081 — Tranche 1 (journalisation et observabilité, DJ3 + DJ5 minimale).

1. access_log : request_id non vide, égal à celui d'un journal services.* de la même requête.
2. Logger enfant services.* : request_id pendant la requête ; "" hors requête.
3. Trace Cloud Logging (logging.googleapis.com/trace) depuis X-Cloud-Trace-Context / traceparent ; absente sinon.
4. logging.captureWarnings : un RuntimeWarning sort en JSON avec sa sévérité.
5. Dockerfile : uvicorn --no-access-log.
6. Troncature : 6 sites de chat_pipeline_shared.py à 80 caractères ; chat_stat_check._LINE_LOG_MAX == 80.
7. Non-régression : une seule ligne access_log par requête journalisée ; /health et /static/ restent exclus.

Tous les textes sont fabriqués par le test (aucune donnée de visiteur).
"""

import io
import json
import logging
import os
import re
import warnings
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from tests.test_v72_quick_wins import loto_patches

# ── Client (même schéma que tests/test_infra.py) ─────────────────────────────

_static_patch = patch("fastapi.staticfiles.StaticFiles.__init__", return_value=None)
_static_call = patch("fastapi.staticfiles.StaticFiles.__call__", return_value=None)
_db_env = patch.dict(os.environ, {"DB_PASSWORD": "fake", "DB_USER": "test", "DB_NAME": "testdb"})

_PROBE_PATH = "/api/t081-probe"
_PROBE_LOGGER = "services.t081_probe"
_TRACE_ID = "0123456789abcdef0123456789abcdef"


def _async_cm_conn(cursor):
    @asynccontextmanager
    async def _cm():
        conn = AsyncMock()
        conn.cursor = AsyncMock(return_value=cursor)
        yield conn
    return _cm


def _get_client():
    with _db_env, _static_patch, _static_call:
        import importlib
        import main as main_mod
        importlib.reload(main_mod)

        @main_mod.app.get(_PROBE_PATH)
        async def _t081_probe():
            logging.getLogger(_PROBE_LOGGER).info("t081 probe")
            return {"ok": True}

        return TestClient(main_mod.app, raise_server_exceptions=False), main_mod


class _Capture:
    """Redirige le gestionnaire JSON de main.py vers un tampon et relit les lignes JSON."""

    def __init__(self, main_mod):
        self.main_mod = main_mod
        self.buf = io.StringIO()

    def __enter__(self):
        self.old = self.main_mod._log_handler.setStream(self.buf)
        return self

    def __exit__(self, *exc):
        self.main_mod._log_handler.setStream(self.old)

    def records(self) -> list[dict]:
        out = []
        for line in self.buf.getvalue().splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def access_logs(self, path: str) -> list[dict]:
        return [r for r in self.records() if r.get("message") == "access_log" and r.get("path") == path]

    def probe(self) -> list[dict]:
        return [r for r in self.records() if r.get("name") == _PROBE_LOGGER]


# ═══════════════════════════════════════════════════════════════════════
# 1 + 2. request_id dans l'access_log et dans les journaux services.*
# ═══════════════════════════════════════════════════════════════════════

class TestRequestId:

    def test_access_log_request_id_matches_services_log(self):
        client, main_mod = _get_client()
        with _Capture(main_mod) as cap:
            resp = client.get(_PROBE_PATH)
        assert resp.status_code == 200
        acc = cap.access_logs(_PROBE_PATH)
        probe = cap.probe()
        assert len(acc) == 1 and len(probe) == 1
        rid = acc[0]["request_id"]
        assert rid and isinstance(rid, str)
        assert probe[0]["request_id"] == rid
        assert resp.headers["x-request-id"] == rid

    def test_incoming_x_request_id_reused_everywhere(self):
        client, main_mod = _get_client()
        with _Capture(main_mod) as cap:
            resp = client.get(_PROBE_PATH, headers={"X-Request-ID": "t081-abc_123"})
        assert resp.headers["x-request-id"] == "t081-abc_123"
        assert cap.access_logs(_PROBE_PATH)[0]["request_id"] == "t081-abc_123"
        assert cap.probe()[0]["request_id"] == "t081-abc_123"

    def test_invalid_x_request_id_replaced(self):
        client, main_mod = _get_client()
        with _Capture(main_mod) as cap:
            resp = client.get(_PROBE_PATH, headers={"X-Request-ID": "bad id!"})
        rid = resp.headers["x-request-id"]
        assert re.fullmatch(r"[0-9a-f]{16}", rid)
        assert cap.access_logs(_PROBE_PATH)[0]["request_id"] == rid

    def test_request_ids_differ_between_requests(self):
        client, main_mod = _get_client()
        with _Capture(main_mod) as cap:
            client.get(_PROBE_PATH)
            client.get(_PROBE_PATH)
        ids = [r["request_id"] for r in cap.access_logs(_PROBE_PATH)]
        assert len(ids) == 2 and ids[0] and ids[1] and ids[0] != ids[1]

    def test_child_logger_outside_request_empty_request_id(self):
        _client, main_mod = _get_client()
        with _Capture(main_mod) as cap:
            logging.getLogger(_PROBE_LOGGER).info("t081 hors requête")
        recs = cap.probe()
        assert len(recs) == 1
        assert recs[0]["request_id"] == ""
        assert main_mod._TRACE_FIELD not in recs[0]

    def test_filter_on_handler_not_root(self):
        _client, main_mod = _get_client()
        assert any(isinstance(f, main_mod.RequestIdFilter) for f in main_mod._log_handler.filters)
        assert not any(type(f).__name__ == "RequestIdFilter" for f in logging.root.filters)

    def test_access_log_no_empty_request_id_on_404(self):
        client, main_mod = _get_client()
        with _Capture(main_mod) as cap:
            resp = client.get("/api/t081-inexistant")
        assert resp.status_code == 404
        acc = cap.access_logs("/api/t081-inexistant")
        assert len(acc) == 1 and acc[0]["request_id"]


# ═══════════════════════════════════════════════════════════════════════
# 3. Trace Cloud Logging
# ═══════════════════════════════════════════════════════════════════════

class TestTrace:

    def test_cloud_trace_header_sets_field(self):
        client, main_mod = _get_client()
        expected = f"projects/{main_mod._TRACE_PROJECT}/traces/{_TRACE_ID}"
        assert main_mod._TRACE_PROJECT
        with _Capture(main_mod) as cap:
            client.get(_PROBE_PATH, headers={"X-Cloud-Trace-Context": f"{_TRACE_ID}/123456;o=1"})
        assert cap.access_logs(_PROBE_PATH)[0][main_mod._TRACE_FIELD] == expected
        assert cap.probe()[0][main_mod._TRACE_FIELD] == expected

    def test_traceparent_header_sets_field(self):
        client, main_mod = _get_client()
        with _Capture(main_mod) as cap:
            client.get(_PROBE_PATH, headers={"traceparent": f"00-{_TRACE_ID}-00f067aa0ba902b7-01"})
        assert cap.access_logs(_PROBE_PATH)[0][main_mod._TRACE_FIELD].endswith(f"/traces/{_TRACE_ID}")

    def test_no_header_no_field_no_error(self):
        client, main_mod = _get_client()
        with _Capture(main_mod) as cap:
            resp = client.get(_PROBE_PATH)
        assert resp.status_code == 200
        assert main_mod._TRACE_FIELD not in cap.access_logs(_PROBE_PATH)[0]
        assert main_mod._TRACE_FIELD not in cap.probe()[0]

    def test_malformed_header_no_field(self):
        client, main_mod = _get_client()
        with _Capture(main_mod) as cap:
            resp = client.get(_PROBE_PATH, headers={"X-Cloud-Trace-Context": "pas-une-trace"})
        assert resp.status_code == 200
        assert main_mod._TRACE_FIELD not in cap.access_logs(_PROBE_PATH)[0]

    def test_trace_parser_unit(self):
        _client, main_mod = _get_client()
        f = main_mod._trace_from_headers
        assert f("", "") == ""
        assert f("0" * 32 + "/1", "") == ""
        assert f(_TRACE_ID, "").endswith(_TRACE_ID)
        assert f(f"{_TRACE_ID};o=1", "").endswith(_TRACE_ID)
        assert f("zz", f"00-{_TRACE_ID}-00f067aa0ba902b7-01").endswith(_TRACE_ID)
        assert f("", "00-xyz-00f067aa0ba902b7-01") == ""


# ═══════════════════════════════════════════════════════════════════════
# 4. Avertissements Python en JSON
# ═══════════════════════════════════════════════════════════════════════

class TestCaptureWarnings:

    def test_runtime_warning_logged_as_json(self):
        # pytest remet warnings.showwarning à zéro à chaque test : on relance la capture comme au démarrage.
        logging.captureWarnings(False)
        try:
            _client, main_mod = _get_client()
            with _Capture(main_mod) as cap:
                with warnings.catch_warnings():
                    warnings.simplefilter("always")
                    warnings.warn("t081 avertissement de test", RuntimeWarning, stacklevel=1)
            recs = [r for r in cap.records() if r.get("name") == "py.warnings"]
            assert len(recs) == 1
            assert recs[0]["severity"] == "WARNING"
            assert "RuntimeWarning" in recs[0]["message"]
            assert "t081 avertissement de test" in recs[0]["message"]
            assert "request_id" in recs[0]
        finally:
            logging.captureWarnings(False)


# ═══════════════════════════════════════════════════════════════════════
# 5. Dockerfile
# ═══════════════════════════════════════════════════════════════════════

class TestDockerfile:

    def test_uvicorn_no_access_log(self):
        with open("Dockerfile", encoding="utf-8") as f:
            cmd = [ln for ln in f if ln.startswith("CMD ")]
        assert len(cmd) == 1
        assert "uvicorn main:app" in cmd[0]
        assert "--no-access-log" in cmd[0]
        assert "--workers 2" in cmd[0] and "--proxy-headers" in cmd[0]


# ═══════════════════════════════════════════════════════════════════════
# 6. Troncature (DJ5 minimale)
# ═══════════════════════════════════════════════════════════════════════

_MSG = ("abcdefghij" * 20)          # 200 caractères fabriqués
_REROUTE = ("KLMNOPQRST" * 20)      # 200 caractères fabriqués (message réécrit)
_HIST = None


def _history():
    from schemas import ChatMessage
    return [ChatMessage(role="user", content="t081 question précédente"),
            ChatMessage(role="assistant", content="t081 réponse précédente")]


def _site_records(caplog, marker: str) -> list[str]:
    return [r.getMessage() for r in caplog.records
            if r.name == "services.chat_pipeline_shared" and marker in r.getMessage()]


def _assert_truncated(texts: list[str], full: str):
    assert texts, "site non atteint"
    for t in texts:
        assert full[:80] in t
        assert full[:81] not in t


class TestTruncation:

    def test_line_log_max_is_80(self):
        import services.chat_stat_check as csc
        assert csc._LINE_LOG_MAX == 80

    @pytest.mark.asyncio
    async def test_site_v125_reroute(self, caplog):
        from services.chat_pipeline import _prepare_chat_context
        caplog.set_level(logging.INFO, logger="services.chat_pipeline_shared")
        with loto_patches(**{"services.chat_pipeline._is_short_continuation": True,
                             "services.chat_pipeline._sql_continuation_reroute": _REROUTE}):
            try:
                await _prepare_chat_context(_MSG, _history(), "loto", MagicMock(), lang="fr")
            except Exception:
                pass  # seul le journal du site compte ; la suite du pipeline n'est pas l'objet du test
        texts = _site_records(caplog, "V125 SQL-continuation reroute")
        _assert_truncated(texts, _MSG)
        _assert_truncated(texts, _REROUTE)

    @pytest.mark.asyncio
    async def test_site_reponse_courte(self, caplog):
        from services.chat_pipeline import _prepare_chat_context
        caplog.set_level(logging.INFO, logger="services.chat_pipeline_shared")
        with loto_patches(**{"services.chat_pipeline._is_short_continuation": True,
                             "services.chat_pipeline._sql_continuation_reroute": None,
                             "services.chat_pipeline._enrich_with_context": "t081 enrichi"}):
            try:
                await _prepare_chat_context(_MSG, _history(), "loto", MagicMock(), lang="fr")
            except Exception:
                pass
        _assert_truncated(_site_records(caplog, "Reponse courte detectee"), _MSG)

    @pytest.mark.asyncio
    async def test_site_refus(self, caplog):
        from services.chat_pipeline import _prepare_chat_context
        caplog.set_level(logging.INFO, logger="services.chat_pipeline_shared")
        with loto_patches(**{"services.chat_pipeline._is_refusal": True}):
            early, _ctx = await _prepare_chat_context(_MSG, _history(), "loto", MagicMock(), lang="fr")
        assert early is not None
        _assert_truncated(_site_records(caplog, "Phase REFUS"), _MSG)

    @pytest.mark.asyncio
    async def test_site_affirmation_avec_contexte(self, caplog):
        from services.chat_pipeline import _prepare_chat_context
        caplog.set_level(logging.INFO, logger="services.chat_pipeline_shared")
        with loto_patches(**{"services.chat_pipeline._is_affirmation_simple": True,
                             "services.chat_pipeline._enrich_with_context": "t081 enrichi"}):
            try:
                await _prepare_chat_context(_MSG, _history(), "loto", MagicMock(), lang="fr")
            except Exception:
                pass
        _assert_truncated(_site_records(caplog, "Affirmation simple avec contexte"), _MSG)

    @pytest.mark.asyncio
    async def test_site_affirmation_sans_contexte(self, caplog):
        from services.chat_pipeline import _prepare_chat_context
        caplog.set_level(logging.INFO, logger="services.chat_pipeline_shared")
        with loto_patches(**{"services.chat_pipeline._is_affirmation_simple": True}):
            early, _ctx = await _prepare_chat_context(_MSG, [], "loto", MagicMock(), lang="fr")
        assert early is not None
        _assert_truncated(_site_records(caplog, "AFFIRMATION_SANS_CONTEXTE"), _MSG)

    @pytest.mark.asyncio
    async def test_site_game_keyword(self, caplog):
        from services.chat_pipeline import _prepare_chat_context
        caplog.set_level(logging.INFO, logger="services.chat_pipeline_shared")
        with loto_patches(**{"services.chat_pipeline._detect_game_keyword_alone": True}):
            early, _ctx = await _prepare_chat_context(_MSG, [], "loto", MagicMock(), lang="fr")
        assert early is not None
        _assert_truncated(_site_records(caplog, "GAME_KEYWORD"), _MSG)

    def test_no_untruncated_message_in_shared_logs(self):
        """Garde statique : aucun appel logger.* de chat_pipeline_shared.py n'insère message / _old_message
        sans tranche (le texte du prompt Gemini, hors journal, n'est pas concerné)."""
        import ast
        with open(os.path.join("services", "chat_pipeline_shared.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        bare = []
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "logger"):
                for sub in ast.walk(node):
                    if isinstance(sub, ast.FormattedValue) and isinstance(sub.value, ast.Name) \
                            and sub.value.id in ("message", "_old_message"):
                        bare.append(node.lineno)
                for arg in node.args[1:]:
                    if isinstance(arg, ast.Name) and arg.id in ("message", "_old_message"):
                        bare.append(node.lineno)
        assert bare == []

    def test_stat_check_log_truncated(self, caplog):
        import services.chat_stat_check as csc
        caplog.set_level(logging.WARNING, logger="services.chat_stat_check")
        csc._log("STAT_MISMATCH", "[T081]", {"phase": "1", "lang": "fr", "game": "loto"}, _MSG, num=1)
        texts = [r.getMessage() for r in caplog.records if r.name == "services.chat_stat_check"]
        _assert_truncated(texts, _MSG)


# ═══════════════════════════════════════════════════════════════════════
# 7. Non-régression : une ligne access_log par requête journalisée
# ═══════════════════════════════════════════════════════════════════════

class TestOneAccessLogPerRequest:

    def test_api_version_one_access_log(self):
        client, main_mod = _get_client()
        with _Capture(main_mod) as cap:
            resp = client.get("/api/version")
        assert resp.status_code == 200
        acc = cap.access_logs("/api/version")
        assert len(acc) == 1 and acc[0]["request_id"]

    def test_404_one_access_log(self):
        client, main_mod = _get_client()
        with _Capture(main_mod) as cap:
            resp = client.get("/t081-page-inexistante")
        assert resp.status_code == 404
        assert len(cap.access_logs("/t081-page-inexistante")) == 1

    def test_health_still_excluded(self):
        """/health reste exclu de l'access_log (I09 V66, inchangé) ; X-Request-ID toujours présent."""
        client, main_mod = _get_client()
        with _Capture(main_mod) as cap:
            with patch.object(main_mod, "db_cloudsql") as mock_db:
                mock_db.get_connection = _async_cm_conn(AsyncMock())
                resp = client.get("/health")
        assert resp.headers.get("x-request-id")
        assert cap.access_logs("/health") == []

    def test_static_still_excluded(self):
        """/static/* reste exclu de l'access_log (I09 V66, inchangé)."""
        client, main_mod = _get_client()
        with _Capture(main_mod) as cap:
            client.get("/static/app.js")
        assert cap.access_logs("/static/app.js") == []

    def test_no_uvicorn_access_record(self):
        client, main_mod = _get_client()
        with _Capture(main_mod) as cap:
            client.get("/api/version")
        assert not [r for r in cap.records() if r.get("name") == "uvicorn.access"]


# ═══════════════════════════════════════════════════════════════════════
# Version
# ═══════════════════════════════════════════════════════════════════════

def test_version_floor():
    from config.version import APP_VERSION
    assert tuple(int(x) for x in APP_VERSION.split(".")) >= (1, 6, 81)
