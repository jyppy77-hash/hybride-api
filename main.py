import os
import re
import time
import uuid
import asyncio
import hashlib
import secrets
import contextvars
from contextlib import asynccontextmanager
from datetime import date, datetime
from email.utils import formatdate

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, FileResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
import httpx
import logging
import sys
from pythonjsonlogger.json import JsonFormatter

import db_cloudsql
from rate_limit import limiter, APIGlobalRateLimitMiddleware
from config.version import __version__, APP_VERSION, APP_NAME, VERSION_DATE, LAST_DEPLOY_DATE
from services.circuit_breaker import gemini_breaker
# V138: top-level imports for origin_auth_middleware (avoid re-import on every reject)
from utils import get_client_ip as _get_client_ip, is_origin_authed as _is_origin_authed
from routes.pages import router as pages_router
from routes.api_data import router as data_router
from routes.api_analyse import router as analyse_router
from routes.api_gemini import router as gemini_router
from routes.api_pdf import router as pdf_router

from routes.api_chat import router as chat_router
from routes.em_data import router as em_data_router
from routes.em_analyse import router as em_analyse_router
from routes.em_pages import router as em_pages_router
from routes.api_chat_em import router as em_chat_router  # Phase 4 — Chatbot EM
from routes.api_ratings import router as ratings_router
from routes.api_data_unified import router as unified_data_router      # Phase 10
from routes.api_analyse_unified import router as unified_analyse_router  # Phase 10
from routes.api_chat_unified import router as unified_chat_router      # Phase 10
from routes.en_em_pages import router as en_em_pages_router            # Phase 11 — EN EuroMillions
from routes.multilang_em_pages import router as multilang_em_router    # P5/5 — PT/ES/DE/NL
from routes.sitemap import router as sitemap_router                    # P5/5 — Dynamic sitemap
from routes.api_sponsor_track import router as sponsor_track_router    # Phase 1/4 — Sponsor tracking
from routes.api_track import router as track_router                    # Phase RT-1 — Universal event tracking
from routes.api_contact import router as contact_router                # V41 — Contact form
from routes.admin import router as admin_router                        # Phase 1/4 — Admin back-office
from routes.launcher import router as launcher_router                  # V53 — Multilingual launcher

# ── JSON structured logging ──
_log_handler = logging.StreamHandler(sys.stdout)
_log_handler.setFormatter(
    JsonFormatter(
        fmt="%(asctime)s %(levelname)s %(name)s %(message)s %(request_id)s",
        rename_fields={"asctime": "timestamp", "levelname": "severity"},
    )
)
logging.root.handlers = [_log_handler]
logging.root.setLevel(logging.INFO)
# 1.6.081 (DJ3) — avertissements Python (RuntimeWarning…) routés vers le logger « py.warnings » :
# ils sortent en JSON par le gestionnaire ci-dessus, en WARNING, au lieu de lignes texte sur stderr.
logging.captureWarnings(True)

logger = logging.getLogger(__name__)

# ── Uptime tracking ──
_STARTED_AT = time.monotonic()


# ── Correlation ID via contextvars (thread-safe / async-safe) ──

_request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")
# 1.6.081 (DJ3) — trace Cloud Logging de la requête (« projects/<id>/traces/<trace> »), vide si aucun en-tête.
_trace_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("trace", default="")
_TRACE_FIELD = "logging.googleapis.com/trace"
# Identifiant de projet : source existante (Vertex AI), GOOGLE_CLOUD_PROJECT / GCP_PROJECT puis constante.
from services.gemini_shared import _VERTEX_PROJECT as _TRACE_PROJECT  # noqa: E402
_CLOUD_TRACE_RE = re.compile(r'^([0-9a-fA-F]{32})(?:[/;]|$)')
_TRACEPARENT_RE = re.compile(r'^[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$')
_VALID_REQUEST_ID = re.compile(r'^[a-zA-Z0-9\-_]{1,64}$')


def _resolve_request_id(raw_id: str) -> str:
    """X-Request-ID entrant s'il est valide, sinon identifiant généré (16 caractères hexadécimaux)."""
    return raw_id if _VALID_REQUEST_ID.match(raw_id) else uuid.uuid4().hex[:16]


def _trace_from_headers(cloud_trace: str, traceparent: str) -> str:
    """Champ trace Cloud Logging depuis X-Cloud-Trace-Context (prioritaire) ou traceparent ; "" sinon."""
    m = _CLOUD_TRACE_RE.match(cloud_trace or "")
    trace_id = m.group(1) if m else ""
    if not trace_id:
        m = _TRACEPARENT_RE.match((traceparent or "").strip())
        trace_id = m.group(1) if m else ""
    if not trace_id or not _TRACE_PROJECT or trace_id.strip("0") == "":
        return ""
    return f"projects/{_TRACE_PROJECT}/traces/{trace_id}"


class RequestIdFilter(logging.Filter):
    """Injecte request_id (et la trace si connue) depuis les ContextVar dans chaque LogRecord.

    1.6.081 (DJ3) : attaché au GESTIONNAIRE JSON (et non plus au logger racine, dont les filtres
    ne voient pas les journaux propagés des loggers enfants « services.* »). Un request_id déjà
    fourni (extra=) est conservé ; hors requête, valeur vide "" et aucun champ trace.
    """

    def filter(self, record):
        if not hasattr(record, "request_id"):
            record.request_id = _request_id_ctx.get("")
        if not hasattr(record, _TRACE_FIELD):
            trace = _trace_ctx.get("")
            if trace:
                setattr(record, _TRACE_FIELD, trace)
        return True


_log_handler.addFilter(RequestIdFilter())

# ── SEO routes set (computed once at import from EM_URLS) ──
from config.templates import EM_URLS as _EM_URLS
from config import killswitch
_EM_LANG_PREFIXES = tuple(f"/{lc}/" for lc in killswitch.ENABLED_LANGS if lc != "fr")
_SEO_ROUTES = {
    "/", "/accueil", "/loto", "/loto/analyse",
    "/loto/statistiques", "/loto/paires", "/faq", "/news",
    "/historique", "/methodologie", "/moteur", "/disclaimer",
    "/mentions-legales", "/politique-confidentialite", "/politique-cookies",
    "/fr", "/en", "/es", "/pt", "/de", "/nl",  # V53 launcher multilang
}
for _lu in _EM_URLS.values():
    _SEO_ROUTES.update(_lu.values())


async def _ensure_monitoring_tables():
    """Create monitoring tables if they don't exist (idempotent)."""
    tables = [
        (
            "CREATE TABLE IF NOT EXISTS metrics_history ("
            "id BIGINT AUTO_INCREMENT PRIMARY KEY, "
            "ts DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "requests_per_second FLOAT DEFAULT 0, error_rate_5xx FLOAT DEFAULT 0, "
            "latency_p50_ms FLOAT DEFAULT 0, latency_p95_ms FLOAT DEFAULT 0, "
            "latency_p99_ms FLOAT DEFAULT 0, active_instances INT DEFAULT 0, "
            "cpu_utilization FLOAT DEFAULT 0, memory_utilization FLOAT DEFAULT 0, "
            "gemini_calls INT DEFAULT 0, gemini_errors INT DEFAULT 0, "
            "gemini_tokens_in INT DEFAULT 0, gemini_tokens_out INT DEFAULT 0, "
            "gemini_avg_ms FLOAT DEFAULT 0, cost_cloud_run_eur FLOAT DEFAULT 0, "
            "cost_cloud_sql_eur FLOAT DEFAULT 0, cost_gemini_eur FLOAT DEFAULT 0, "
            "cost_total_eur FLOAT DEFAULT 0, INDEX idx_ts (ts)"
            ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        ),
        (
            "CREATE TABLE IF NOT EXISTS gemini_tracking ("
            "id BIGINT AUTO_INCREMENT PRIMARY KEY, "
            "ts DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "call_type VARCHAR(50) NOT NULL DEFAULT '', "
            "lang VARCHAR(10) NOT NULL DEFAULT 'fr', "
            "tokens_in INT NOT NULL DEFAULT 0, tokens_out INT NOT NULL DEFAULT 0, "
            "duration_ms INT NOT NULL DEFAULT 0, is_error TINYINT NOT NULL DEFAULT 0, "
            "INDEX idx_ts (ts), INDEX idx_type_lang (call_type, lang)"
            ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        ),
        (
            "CREATE TABLE IF NOT EXISTS metrics_snapshot_lock ("
            "id INT PRIMARY KEY, "
            "locked_until DATETIME NOT NULL DEFAULT '2000-01-01 00:00:00'"
            ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        ),
    ]
    for sql in tables:
        try:
            await db_cloudsql.async_query(sql)
        except Exception as e:
            logger.warning("Auto-migrate monitoring table: %s", e)


async def _supervised_task(coro, name: str):
    """I02 V66: Wrapper that logs exceptions from background tasks instead of silently dying."""
    try:
        await coro
    except Exception:
        logger.exception("[TASK] %s failed", name)


async def _supervised_loop(coro_fn, name: str, restart_delay: float = 60.0):
    """I03 V67: Wrapper for long-running loop tasks (e.g. periodic refresh).

    If the coroutine crashes, logs the exception and restarts after restart_delay seconds.
    Prevents silent death of infinite-loop background tasks.
    """
    while True:
        try:
            await coro_fn()
            return  # Normal exit (if the coroutine ever returns)
        except Exception:
            logger.exception("[TASK] %s crashed — restarting in %.0fs", name, restart_delay)
            await asyncio.sleep(restart_delay)


@asynccontextmanager
async def lifespan(app):
    """Startup/shutdown : client HTTP partage + pool DB + cache."""
    from services.cache import init_cache, close_cache
    app.state.httpx_client = httpx.AsyncClient(timeout=20.0)
    await db_cloudsql.init_pool()
    await db_cloudsql.init_pool_readonly()
    await init_cache()
    await _ensure_monitoring_tables()
    # V126 4/5: build DB schema whitelist (DESCRIBE) — non-blocking fallback static
    try:
        from services.chat_pipeline_gemini import _build_schema_whitelist
        await _build_schema_whitelist()
    except Exception as _e:
        logger.error("V126 4/5 schema whitelist boot failed: %s", _e)
    # Non-blocking retention cleanup (90 days) — I02 V66: supervised
    from services.gcp_monitoring import cleanup_event_log, cleanup_chat_log, cleanup_gemini_tracking
    asyncio.create_task(_supervised_task(cleanup_event_log(days=90), "cleanup_event_log"))
    asyncio.create_task(_supervised_task(cleanup_chat_log(days=90), "cleanup_chat_log"))
    asyncio.create_task(_supervised_task(cleanup_gemini_tracking(days=90), "cleanup_gemini_tracking"))
    # Non-blocking bot IP refresh — immediate + every 6h
    # NOTE AUDIT 2026-03-19: periodic refresh keeps IPsum/Tor/crawler lists fresh
    # on long-lived Cloud Run instances (instances can live hours).
    async def _periodic_bot_refresh():
        from config.bot_ips import refresh_from_remote
        while True:
            try:
                stats = await refresh_from_remote(app.state.httpx_client)
                logger.info("[BOT_IPS] Refresh completed: %s", stats)
            except Exception as e:
                logger.warning("[BOT_IPS] Refresh failed, using current lists: %s", e)
            await asyncio.sleep(6 * 3600)  # 6h
    asyncio.create_task(_supervised_loop(_periodic_bot_refresh, "periodic_bot_refresh"))
    # V122 Phase 2/4 — Flush AI bot access counters every 60s to ai_bot_access_log
    async def _periodic_ai_counter_flush():
        from services.bot_feeds_monitor import flush_ai_bot_counters
        while True:
            await asyncio.sleep(60)
            try:
                await flush_ai_bot_counters()
            except Exception as e:
                logger.warning("[AI_BOTS] flush failed (retry next cycle): %s", e)
    asyncio.create_task(_supervised_loop(_periodic_ai_counter_flush, "periodic_ai_counter_flush"))
    # V97: IndexNow ping post-deploy (fire-and-forget, 30s delay, prod only)
    if os.getenv("K_SERVICE") and os.getenv("ENVIRONMENT", "").lower() != "staging":
        async def _indexnow_post_deploy():
            await asyncio.sleep(30)
            from services.indexnow import submit_all_sitemap_urls
            result = await submit_all_sitemap_urls(client=app.state.httpx_client)
            logger.info("[INDEXNOW] Post-deploy ping: %s", result)
        asyncio.create_task(_supervised_task(_indexnow_post_deploy(), "indexnow_post_deploy"))
    yield
    await close_cache()
    await db_cloudsql.close_pool_readonly()
    await db_cloudsql.close_pool()
    await app.state.httpx_client.aclose()


app = FastAPI(
    title="HYBRIDE API",
    description="Moteur HYBRIDE_OPTIMAL_V1 — API officielle",
    version=__version__,
    redirect_slashes=False,
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

# Rate limiter (slowapi)
app.state.limiter = limiter


def _rate_limit_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=429,
        content={"error": "Trop de requetes. Reessayez dans quelques instants."}
    )


app.add_exception_handler(RateLimitExceeded, _rate_limit_handler)


# Page 404 HTML personnalisée (SEO + UX)
@app.exception_handler(StarletteHTTPException)
async def custom_http_exception_handler(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404:
        with open("ui/404.html", "r", encoding="utf-8") as f:
            html_404 = f.read()
        return HTMLResponse(content=html_404, status_code=404)
    return JSONResponse(content={"detail": exc.detail}, status_code=exc.status_code)

# Rate limiting middleware
app.add_middleware(SlowAPIMiddleware)
app.add_middleware(APIGlobalRateLimitMiddleware)   # P1-1: 60 req/min on /api/*

# CORS
_cors_origins = [
    "https://lotoia.fr",
    "https://www.lotoia.fr",
]
_extra_origins = os.getenv("ALLOWED_ORIGINS", "")
if _extra_origins:
    _cors_origins.extend(o.strip() for o in _extra_origins.split(",") if o.strip())
if not os.getenv("K_SERVICE"):  # localhost uniquement en dev local
    _cors_origins.append("http://localhost:8080")

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


# =========================
# Correlation ID middleware
# =========================

@app.middleware("http")
async def correlation_id_middleware(request: Request, call_next):
    """Genere un UUID par requete, l'injecte dans les logs et le header de reponse.

    1.6.081 (DJ3) : l'identifiant est désormais fixé en amont par AccessLogMiddleware (couche la plus
    externe) dans request.state ; il est réutilisé ici tel quel. Repli inchangé si absent.
    """
    request_id = getattr(request.state, "request_id", None) or _resolve_request_id(
        request.headers.get("x-request-id", ""))
    request.state.request_id = request_id
    trace = getattr(request.state, "trace", None)
    if trace is None:
        trace = _trace_from_headers(request.headers.get("x-cloud-trace-context", ""),
                                    request.headers.get("traceparent", ""))

    # Injecter via contextvars (async-safe, pas de race condition)
    token = _request_id_ctx.set(request_id)
    trace_token = _trace_ctx.set(trace)
    try:
        response = await call_next(request)
    finally:
        _trace_ctx.reset(trace_token)
        _request_id_ctx.reset(token)

    response.headers["X-Request-ID"] = request_id
    return response


# =========================
# Security Headers
# =========================

_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://www.googletagmanager.com https://cloud.umami.is https://cdnjs.cloudflare.com; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "img-src 'self' data: https://*.google-analytics.com https://*.googletagmanager.com https://*.google.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "connect-src 'self' https://www.googletagmanager.com https://*.google-analytics.com https://analytics.google.com https://*.analytics.google.com https://cloud.umami.is https://api-gateway.umami.dev https://gateway.umami.is; "
    "frame-ancestors 'none'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "worker-src 'none'; "
    "upgrade-insecure-requests"
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """Injecte les headers de securite sur toutes les reponses."""
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = _CSP
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains; preload"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=(), bluetooth=(), serial=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    # X-Robots-Tag: prevent indexing of API/admin endpoints (defense-in-depth)
    if request.url.path.startswith(("/api/", "/admin/")):
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


# =========================
# CSRF Origin validation (S01)
# =========================
_ALLOWED_ORIGINS = {"https://lotoia.fr", "https://www.lotoia.fr"}
if _extra_origins:
    _ALLOWED_ORIGINS.update(o.strip() for o in _extra_origins.split(",") if o.strip())
if not os.getenv("K_SERVICE"):
    _ALLOWED_ORIGINS.add("http://localhost:8000")
    _ALLOWED_ORIGINS.add("http://localhost:8080")
    _ALLOWED_ORIGINS.add("http://127.0.0.1:8000")
    _ALLOWED_ORIGINS.add("http://127.0.0.1:8080")


@app.middleware("http")
async def csrf_origin_check(request: Request, call_next):
    """Validate Origin/Referer on POST requests (CSRF protection).

    Policy: reject when Origin (or Referer fallback) is present but not in whitelist.
    If both absent → allow (non-browser API client, not a CSRF vector).
    Matches Django/Rails standard: browsers always send Origin on cross-origin POST.
    """
    if request.method == "POST":
        origin = request.headers.get("origin") or ""
        if not origin:
            referer = request.headers.get("referer") or ""
            if referer:
                from urllib.parse import urlparse
                parsed = urlparse(referer)
                origin = f"{parsed.scheme}://{parsed.netloc}"
        # Only reject if an origin was found but doesn't match whitelist
        if origin and origin not in _ALLOWED_ORIGINS:
            return JSONResponse(status_code=403, content={"detail": "Origin not allowed"})
    return await call_next(request)


# =========================
# Canonical Domain (SEO only: www → root)
# =========================
@app.middleware("http")
async def canonical_www_redirect(request: Request, call_next):
    """Redirige UNIQUEMENT www.lotoia.fr → lotoia.fr (SEO canonical)."""
    host = request.headers.get("host", "").split(":")[0].lower()

    # Seul www.lotoia.fr est redirigé vers lotoia.fr
    if host == "www.lotoia.fr":
        proto = request.headers.get("x-forwarded-proto", "https")
        path = request.url.path
        query = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(url=f"{proto}://lotoia.fr{path}{query}", status_code=301)

    # Tous les autres hosts passent sans modification
    return await call_next(request)


# =========================
# SEO: force 301 HTTP → HTTPS (filet de sécurité)
# Le 302 principal vient du GFE Cloud Run (hors contrôle applicatif).
# Ce middleware intercepte les requêtes HTTP qui atteindraient l'app.
# =========================
@app.middleware("http")
async def redirect_http_to_https(request: Request, call_next):
    """301 redirect si x-forwarded-proto indique HTTP."""
    if request.headers.get("x-forwarded-proto") == "http":
        url = str(request.url).replace("http://", "https://", 1)
        return RedirectResponse(url=url, status_code=301)
    return await call_next(request)


# =========================
# SEO: strip trailing slash → 301 redirect (redirect_slashes=False)
# =========================
@app.middleware("http")
async def strip_trailing_slash(request: Request, call_next):
    """301 redirect /foo/ → /foo (sauf racine /)."""
    path = request.url.path
    if path != "/" and path.endswith("/"):
        clean = path.rstrip("/")
        query = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(url=f"{clean}{query}", status_code=301)
    return await call_next(request)


# Cycle 2A 1B : routes dont ETag / Last-Modified / 304 sont gérés par la route elle-même
# (liés à la date du dernier tirage). Condition sur le CHEMIN uniquement : les FileResponse
# (serve_page) posent leurs propres etag/last-modified, que le middleware doit continuer d'écraser.
# Cycle 2A lot (b) : + /loto/numeros-les-plus-sortis (valeurs rendues serveur, 1.6.053).
_DATA_DATED_ROUTES = frozenset({"/loto/statistiques", "/loto/numeros-les-plus-sortis"})


# Middleware cache headers SEO + ETag
@app.middleware("http")
async def add_cache_headers(request: Request, call_next):
    path = request.url.path

    # S13: ETag — check If-None-Match BEFORE processing (HTML pages only, not /api/ or /static/)
    _is_html_route = not path.startswith(("/api/", "/static/", "/ui/static/"))
    _route_dated = path in _DATA_DATED_ROUTES
    if _is_html_route and request.method == "GET" and not _route_dated:
        etag = f'"{hashlib.md5(f"{APP_VERSION}:{path}".encode()).hexdigest()}"'
        if_none_match = request.headers.get("if-none-match", "")
        if if_none_match == etag:
            from starlette.responses import Response
            return Response(status_code=304, headers={"ETag": etag})

    response = await call_next(request)

    # S13: ETag — add on HTML responses (skip streaming/SSE)
    content_type = response.headers.get("content-type", "")
    if _is_html_route and not _route_dated and "text/html" in content_type and response.status_code < 300:
        etag = f'"{hashlib.md5(f"{APP_VERSION}:{path}".encode()).hexdigest()}"'
        response.headers["ETag"] = etag

    # Cache long pour assets statiques
    if path.startswith("/static/") or path.startswith("/ui/static/"):
        if path.endswith((".css", ".js")):
            response.headers["Cache-Control"] = "public, max-age=604800"  # 7 jours
        elif path.endswith((".png", ".jpg", ".jpeg", ".svg", ".ico", ".webp")):
            response.headers["Cache-Control"] = "public, max-age=2592000"  # 30 jours

    # Cache court pour pages HTML (SEO routes) — skip redirects (kill switch 302)
    # V123.1 hotfix: `private` (was `public`) pour empêcher le GFE Cloud Run / Cloudflare
    # de cacher côté edge. Un cache edge partagé sert la même réponse à tous les UAs,
    # ce qui fait que UmamiOwnerFilterMiddleware ne tourne jamais pour les AI bots
    # arrivant après un humain → __IS_AI_BOT__ jamais injecté. Browser cache conservé (1h).
    if (path.endswith(".html") or path in _SEO_ROUTES) and response.status_code < 300:
        response.headers["Cache-Control"] = "private, max-age=3600"  # 1 heure browser-only

    # Last-Modified sur les pages HTML uniquement — date fixe = LAST_DEPLOY_DATE
    content_type = response.headers.get("content-type", "")
    if "text/html" in content_type and not _route_dated:
        deploy_dt = datetime.strptime(LAST_DEPLOY_DATE, "%Y-%m-%d")
        stamp = time.mktime(deploy_dt.timetuple())
        response.headers["Last-Modified"] = formatdate(
            timeval=stamp, localtime=False, usegmt=True,
        )

    # Vary: Accept-Language + Content-Language sur les routes EM multilingues uniquement.
    # Les pages Loto FR-only n'ont pas Vary (mono-langue, pas de content negotiation).
    if path.startswith(_EM_LANG_PREFIXES) or path.startswith("/euromillions"):
        response.headers["Vary"] = "Accept-Language"
        # Content-Language: detect lang from path prefix
        _cl_lang = "fr"
        for _lp in ("en", "es", "pt", "de", "nl"):
            if path.startswith(f"/{_lp}/"):
                _cl_lang = _lp
                break
        response.headers["Content-Language"] = _cl_lang

    # Content-Language: fr fallback on all HTML pages without one (Loto FR)
    content_type = response.headers.get("content-type", "")
    if "text/html" in content_type and "Content-Language" not in response.headers:
        response.headers["Content-Language"] = "fr"

    return response


# =========================
# SEO: 301 redirect /ui/*.html → clean URL
# =========================

_UI_HTML_TO_CLEAN_URL = {
    "index.html": "/accueil",
    "launcher.html": "/",
    "accueil.html": "/accueil",
    "loto.html": "/loto",
    "simulateur.html": "/loto/analyse",
    "statistiques.html": "/loto/statistiques",
    "faq.html": "/faq",
    "news.html": "/news",
    "historique.html": "/historique",
    "methodologie.html": "/methodologie",
    "moteur.html": "/moteur",
    "disclaimer.html": "/disclaimer",
    "mentions-legales.html": "/mentions-legales",
    "politique-confidentialite.html": "/politique-confidentialite",
    "politique-cookies.html": "/politique-cookies",
    "pronostics.html": "/loto",
    "chatbot.html": "/loto",
    # Sprint 3-3.5 (22/02/2026)
    "loto-ia.html": "/loto/intelligence-artificielle",
    "a-propos.html": "/a-propos",
    "hybride.html": "/hybride",
    "numeros-plus-sortis.html": "/loto/numeros-les-plus-sortis",
    "paires.html": "/loto/paires",
}

_UI_EM_HTML_TO_CLEAN_URL = {
    "accueil-em.html": "/euromillions",
    "euromillions.html": "/euromillions/generateur",
    "simulateur-em.html": "/euromillions/simulateur",
    "statistiques-em.html": "/euromillions/statistiques",
    "historique-em.html": "/euromillions/historique",
    "faq-em.html": "/euromillions/faq",
    "news-em.html": "/euromillions/news",
}

_UI_EN_EM_HTML_TO_CLEAN_URL = {
    "home.html": "/en/euromillions",
    "generator.html": "/en/euromillions/generator",
    "simulator.html": "/en/euromillions/simulator",
    "statistics.html": "/en/euromillions/statistics",
    "history.html": "/en/euromillions/history",
    "faq.html": "/en/euromillions/faq",
    "news.html": "/en/euromillions/news",
}


@app.middleware("http")
async def redirect_ui_html_to_seo(request: Request, call_next):
    """301 redirect /ui/<page>.html and /ui/em/<page>.html → clean URL (SEO dedup)."""
    path = request.url.path
    if path.startswith("/ui/") and path.endswith(".html"):
        filename = path[len("/ui/"):]
        clean_url = _UI_HTML_TO_CLEAN_URL.get(filename)
        if not clean_url and filename.startswith("em/"):
            em_filename = filename[len("em/"):]
            clean_url = _UI_EM_HTML_TO_CLEAN_URL.get(em_filename)
        if not clean_url and filename.startswith("en/euromillions/"):
            en_filename = filename[len("en/euromillions/"):]
            clean_url = _UI_EN_EM_HTML_TO_CLEAN_URL.get(en_filename)
        if clean_url:
            query = f"?{request.url.query}" if request.url.query else ""
            return RedirectResponse(url=f"{clean_url}{query}", status_code=301)
    return await call_next(request)


# =========================
# HEAD method support — Pure ASGI middleware (SEO crawlers / monitoring)
# BaseHTTPMiddleware has known issues with FileResponse; raw ASGI is reliable.
# =========================

class HeadMethodMiddleware:
    """Convert HEAD → GET at the ASGI level, then strip the response body."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "HEAD":
            await self.app(scope, receive, send)
            return

        # Switch method so downstream routes match GET handlers
        scope["method"] = "GET"
        body_sent = False

        async def send_wrapper(message):
            nonlocal body_sent
            if message["type"] == "http.response.start":
                # Strip Content-Length (body will be empty)
                headers = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if k.lower() != b"content-length"
                ]
                await send({**message, "headers": headers})
            elif message["type"] == "http.response.body":
                if not body_sent:
                    body_sent = True
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
                # Ignore subsequent body chunks (streaming responses)
            else:
                await send(message)

        await self.app(scope, receive, send_wrapper)


app.add_middleware(HeadMethodMiddleware)

# P1 i18n — Language detection (sets request.state.lang + ctx_lang ContextVar)
from middleware.i18n_middleware import I18nMiddleware
app.add_middleware(I18nMiddleware)


# =========================
# Umami owner-IP filter — Pure ASGI middleware
# Injects <script>window.__OWNER__=true;</script> before </head> when the
# visitor is the site owner. Combined with data-before-send="umamiBeforeSend"
# on the Umami script tag, this silently blocks analytics for the owner.
# =========================

from utils import is_owner_ip as _is_owner_ip  # V87 F04 — single source of truth

logger.info("UmamiOwnerFilter: OWNER_IP=%r OWNER_IPV6=%r",
            os.environ.get("OWNER_IP", ""), os.environ.get("OWNER_IPV6", ""))

_OWNER_INJECT = b'<script>window.__OWNER__=true;</script>\n</head>'
_OWNER_BODY_ATTR = (b' data-owner="1"', b"<body")
# V123 Phase 2.5 Extension A — AI bot marker for analytics guards
_AI_BOT_INJECT = b'<script>window.__IS_AI_BOT__=true;</script>\n</head>'
# Politique Cache-Control unique : 200 HTML injecté (owner / bots IA) + 304 des routes datées (1B)
_INJECTED_CACHE_CONTROL = b"private, no-cache"


def _extract_ua_from_scope(scope) -> str:
    """Read User-Agent header from ASGI scope (lowercased, max 500 chars)."""
    for k, v in scope.get("headers", []):
        if k == b"user-agent":
            try:
                return v.decode("latin-1", errors="replace")[:500]
            except Exception:
                return ""
    return ""


class UmamiOwnerFilterMiddleware:
    """Inject window.__OWNER__=true AND/OR window.__IS_AI_BOT__=true into HTML
    responses for owner IP and/or detected AI bots (V123 Phase 2.5 Extension A).

    Both flags skip external analytics (GA4, Umami cloud, Wysistat ACPM) via
    client-side guards in analytics.js + tracker.js + umamiBeforeSend callback.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Extract client IP from x-forwarded-for (Cloud Run proxy)
        from utils import get_client_ip_from_scope
        client_ip = get_client_ip_from_scope(scope)

        path = scope.get("path", "")
        is_owner = _is_owner_ip(client_ip)

        # V123 Phase 2.5 — detect AI bot by UA (same matching as ip_ban_middleware)
        is_ai_bot = False
        if not is_owner:  # owner always wins
            ua = _extract_ua_from_scope(scope)
            if ua:
                try:
                    from config.ai_bots import match_ai_bot, AI_BOTS_WHITELIST_ENABLED
                    if AI_BOTS_WHITELIST_ENABLED and match_ai_bot(ua):
                        is_ai_bot = True
                except Exception:
                    pass

        if not is_owner and not is_ai_bot:
            await self.app(scope, receive, send)
            return

        if is_owner:
            logger.info("UmamiOwnerFilter: INJECT __OWNER__ | ip=%s path=%s", client_ip, path)
        elif is_ai_bot:
            logger.debug("UmamiOwnerFilter: INJECT __IS_AI_BOT__ | ip=%s path=%s", client_ip, path)

        # Flag(s) to inject — check response content-type first
        is_html = False
        body_chunks = []

        async def send_wrapper(message):
            nonlocal is_html, body_chunks

            if message["type"] == "http.response.start":
                # Cycle 2A 1B : le 304 de la route datée (sans content-type, donc non injecté)
                # doit porter la même politique que son 200 injecté (owner / bots IA dont Googlebot).
                if message.get("status") == 304 and path in _DATA_DATED_ROUTES:
                    headers_304 = [(k, v) for k, v in message.get("headers", [])
                                   if k.lower() != b"cache-control"]
                    headers_304.append((b"cache-control", _INJECTED_CACHE_CONTROL))
                    await send({**message, "headers": headers_304})
                    return
                hdrs = dict(message.get("headers", []))
                ct = hdrs.get(b"content-type", b"").decode().lower()
                is_html = "text/html" in ct
                if not is_html:
                    await send(message)
                else:
                    body_chunks.append(("start", message))
                return

            if message["type"] == "http.response.body":
                if not is_html:
                    await send(message)
                    return

                body_chunks.append(("body", message.get("body", b"")))
                more = message.get("more_body", False)
                if not more:
                    full_body = b"".join(
                        chunk for tag, chunk in body_chunks if tag == "body"
                    )
                    # Build a single inject block with the flags that apply
                    inject_scripts = b""
                    if is_owner:
                        inject_scripts += b'<script>window.__OWNER__=true;</script>\n'
                    if is_ai_bot:
                        inject_scripts += b'<script>window.__IS_AI_BOT__=true;</script>\n'
                    full_body = full_body.replace(b"</head>", inject_scripts + b"</head>", 1)
                    if is_owner:
                        full_body = full_body.replace(b"<body", b"<body" + _OWNER_BODY_ATTR[0], 1)
                    if is_ai_bot:
                        full_body = full_body.replace(b"<body", b"<body" + b' data-ai-bot="1"', 1)

                    start_msg = body_chunks[0][1]
                    new_headers = [
                        (k, v) for k, v in start_msg.get("headers", [])
                        if k.lower() not in (b"content-length", b"cache-control")
                    ]
                    new_headers.append(
                        (b"content-length", str(len(full_body)).encode())
                    )
                    # Injected responses must NOT be cached by intermediaries
                    # (Google Frontend would serve flags to all visitors)
                    new_headers.append(
                        (b"cache-control", _INJECTED_CACHE_CONTROL)
                    )
                    await send({**start_msg, "headers": new_headers})
                    await send({
                        "type": "http.response.body",
                        "body": full_body,
                        "more_body": False,
                    })
                return

            await send(message)

        await self.app(scope, receive, send_wrapper)


app.add_middleware(UmamiOwnerFilterMiddleware)

# GZip APRÈS UmamiOwnerFilter — le filtre doit voir le HTML non compressé
app.add_middleware(GZipMiddleware, minimum_size=500)

# ── EM Access Control (owner-only until public launch 15/03/2026) ──
from middleware.em_access_control import em_access_middleware
app.middleware("http")(em_access_middleware)

# ── IP Ban middleware (blocks banned IPs → 403, cache 60s) ──
from middleware.ip_ban import ip_ban_middleware
app.middleware("http")(ip_ban_middleware)


# =========================
# V138 — Origin Auth middleware (anti-bypass Cloudflare → Cloud Run direct)
# =========================
# Position d'exécution : 2 (juste après AccessLog outermost).
# Bloque le bypass *.run.app direct AVANT ip_ban + em_access + GZip + tous les
# middlewares coûteux. Mode fail-open : si ORIGIN_AUTH_SECRET env var vide
# → laisse passer (déploiement progressif Phase 1).
# Cf. docs/AUDIT_360_SECURITY.md F03 P0.

# Whitelist paths : Cloud Run probes + SEO crawlers + RFC files + statiques
# (toujours laissés passer même si SECRET défini, car appelés par GFE/bots
# qui ne passent pas par Cloudflare).
_ORIGIN_AUTH_WHITELIST_PATHS = frozenset({
    "/health",                          # Cloud Run liveness/startup probe (cloudbuild.yaml:81-82)
    "/api/version",                     # Cloud Build smoke test post-deploy + endpoint public simple
    "/robots.txt",                      # SEO crawlers + V123 AI bots Cat A
    "/sitemap.xml",                     # SEO crawlers
    "/favicon.ico",                     # browsers default
    "/favicon.svg",
    "/apple-touch-icon.png",
    "/site.webmanifest",                # V77-ter
    "/.well-known/security.txt",        # F01 P0 audit V137.D (RFC 9116)
    "/.well-known/change-password",     # bonus
    "/BingSiteAuth.xml",                # V77-ter Bing verification
})


@app.middleware("http")
async def origin_auth_middleware(request: Request, call_next):
    """V138 — Reject requests bypassing Cloudflare (direct *.run.app hits).

    Pipeline:
      1. If path in whitelist → pass (Cloud Run probes + SEO + RFC files)
      2. Else: delegate to utils.is_origin_authed() (fail-open if no secret)
      3. If unauthorized: 403 Forbidden + log [ORIGIN_AUTH] WARNING
    """
    if request.url.path in _ORIGIN_AUTH_WHITELIST_PATHS:
        return await call_next(request)

    if _is_origin_authed(request):
        return await call_next(request)

    # Rejet : log structuré + 403 minimal (pas de leak info, pas d'écho secret)
    client_ip = _get_client_ip(request)
    ua = request.headers.get("user-agent", "")[:200]
    logger.warning(
        "[ORIGIN_AUTH] rejected path=%s ip=%s ua=%s",
        request.url.path, client_ip, ua,
    )
    return Response(content=b"Forbidden", status_code=403, media_type="text/plain")


# ── I09 V66: Access log middleware (ASGI — outermost, measures total latency) ──
# Added LAST so it executes FIRST in Starlette's reversed middleware stack.

_ACCESS_LOG_SKIP = frozenset({"/health", "/favicon.ico"})
_ACCESS_LOG_SKIP_PREFIXES = ("/static/", "/ui/static/")


class AccessLogMiddleware:
    """I09 V66: Log method, path, status, duration_ms, client_ip, request_id for every request.

    Pure ASGI — no body buffering, SSE-safe.
    Skips static assets and /health to keep logs clean.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # 1.6.081 (DJ3) — request_id et trace fixés ICI, dans la couche la plus externe : le contexte couvre
        # toute la requête (middlewares externes compris) et reste actif quand l'access_log est écrit
        # (avant : lu après la remise à zéro par correlation_id_middleware → ""). request.state les
        # transmet à correlation_id_middleware, qui les réutilise (même X-Request-ID en réponse).
        headers = {}
        for k, v in scope.get("headers") or []:
            if k in (b"x-request-id", b"x-cloud-trace-context", b"traceparent"):
                headers.setdefault(k, v.decode("latin-1"))
        request_id = _resolve_request_id(headers.get(b"x-request-id", ""))
        trace = _trace_from_headers(headers.get(b"x-cloud-trace-context", ""), headers.get(b"traceparent", ""))
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        state["trace"] = trace
        rid_token = _request_id_ctx.set(request_id)
        trace_token = _trace_ctx.set(trace)
        try:
            await self._handle(scope, receive, send, request_id)
        finally:
            _trace_ctx.reset(trace_token)
            _request_id_ctx.reset(rid_token)

    async def _handle(self, scope, receive, send, request_id: str):
        path = scope.get("path", "")
        if path in _ACCESS_LOG_SKIP or path.startswith(_ACCESS_LOG_SKIP_PREFIXES):
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "?")
        start = time.perf_counter()
        status_code = 0

        async def send_wrapper(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message.get("status", 0)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000, 1)
            from utils import get_client_ip_from_scope, log_client_ip_diag
            client_ip = get_client_ip_from_scope(scope)
            log_client_ip_diag(scope)

            if status_code >= 500:
                logger.error(
                    "access_log", extra={"method": method, "path": path,
                    "status_code": status_code, "duration_ms": duration_ms,
                    "client_ip": client_ip, "request_id": request_id})
            elif duration_ms > 3000:
                logger.warning(
                    "access_log", extra={"method": method, "path": path,
                    "status_code": status_code, "duration_ms": duration_ms,
                    "client_ip": client_ip, "request_id": request_id})
            else:
                logger.info(
                    "access_log", extra={"method": method, "path": path,
                    "status_code": status_code, "duration_ms": duration_ms,
                    "client_ip": client_ip, "request_id": request_id})


app.add_middleware(AccessLogMiddleware)


# =========================
# Block sensitive static paths
# =========================

@app.get("/ui/templates/{rest:path}", include_in_schema=False)
async def block_templates_access(rest: str):
    """Block direct access to Jinja2 template sources."""
    return HTMLResponse(status_code=404, content="Not Found")


# =========================
# Favicon (racine)
# =========================

@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    """Serve favicon.ico from project root with correct Content-Type."""
    return FileResponse("favicon.ico", media_type="image/x-icon")


# =========================
# IndexNow verification key (V97)
# =========================

from services.indexnow import INDEXNOW_KEY as _INDEXNOW_KEY

if _INDEXNOW_KEY:
    @app.get(f"/{_INDEXNOW_KEY}.txt", include_in_schema=False)
    async def indexnow_key_file():
        """Serve IndexNow verification key file (text/plain)."""
        from starlette.responses import Response as _Resp
        return _Resp(content=_INDEXNOW_KEY, media_type="text/plain")


# =========================
# Static UI
# =========================

# Sert les fichiers CSS / JS / IMAGES
app.mount("/ui/static", StaticFiles(directory="ui/static"), name="ui-static")

# Compatibilité Claude / Laragon : chemins /static/...
app.mount("/static", StaticFiles(directory="ui/static"), name="static")

# Sert les pages HTML
app.mount("/ui", StaticFiles(directory="ui"), name="ui")


# =========================
# Routes (incluses via APIRouter)
# =========================

app.include_router(launcher_router)  # V53 — before pages_router (GET / redirect)
app.include_router(pages_router)
app.include_router(data_router)
app.include_router(analyse_router)
app.include_router(gemini_router)
app.include_router(pdf_router)
app.include_router(chat_router)
app.include_router(em_data_router)
app.include_router(em_analyse_router)
app.include_router(em_pages_router)
app.include_router(em_chat_router)
app.include_router(ratings_router)
# Phase 10 — Unified routes /api/{game}/...
app.include_router(unified_data_router)
app.include_router(unified_analyse_router)
app.include_router(unified_chat_router)
# Phase 11 — English EuroMillions pages
app.include_router(en_em_pages_router)
# P5/5 — Multilingual EM pages (PT/ES/DE/NL) + dynamic sitemap
app.include_router(multilang_em_router)
app.include_router(sitemap_router)
# Phase 1/4 — Admin back-office + sponsor tracking
app.include_router(sponsor_track_router)
app.include_router(track_router)
app.include_router(contact_router)
app.include_router(admin_router)


# =========================
# Version API (centralisation frontend)
# =========================

@app.get("/api/version")
async def api_version():
    """Retourne la version centralisee pour injection frontend."""
    return {
        "version": APP_VERSION,
        "name": APP_NAME,
        "date": VERSION_DATE,
    }


# =========================
# Health (ameliore R-28)
# =========================

@app.get("/health")
async def health():
    """Endpoint healthcheck Cloud Run — BDD + Gemini + Redis + uptime."""
    db_status = "ok"
    try:
        async with db_cloudsql.get_connection() as conn:
            cur = await conn.cursor()
            await cur.execute("SELECT 1")
    except Exception:
        db_status = "unreachable"

    # V127 — état des 3 breakers per-phase (chat/sql/pitch)
    from services.circuit_breaker import ALL_BREAKERS
    gemini_breakers = {name: b.state for name, b in ALL_BREAKERS.items()}
    gemini_status = "ok" if all(s == "closed" for s in gemini_breakers.values()) else "circuit_open"

    # I01 V67: Redis health check (cache is non-critical — doesn't affect overall status)
    redis_status = "ok"
    try:
        from services.cache import cache_set, cache_get
        await cache_set("health_ping", "1", ttl=60)
        val = await cache_get("health_ping")
        if val is None:
            redis_status = "unavailable"
    except Exception:
        redis_status = "unavailable"

    overall = "ok"
    if db_status != "ok":
        overall = "degraded"

    return {
        "status": overall,
        "engine": "HYBRIDE_OPTIMAL_V1",
        "version": __version__,
        "database": db_status,
        "gemini": gemini_status,
        "gemini_breakers": gemini_breakers,
        "redis": redis_status,
        "uptime_seconds": round(time.monotonic() - _STARTED_AT),
    }


# =========================
# SEO Redirections 301
# =========================

def _redirect_301_keep_query(request: Request, url: str) -> RedirectResponse:
    """301 vers une cible interne fixe, query string conservée (UTM, gclid…) — lot redirection."""
    query = f"?{request.url.query}" if request.url.query else ""
    return RedirectResponse(url=f"{url}{query}", status_code=301)


@app.get("/analyse", include_in_schema=False)
async def redirect_analyse(request: Request):
    return _redirect_301_keep_query(request, "/loto/analyse")


# Doublons de contenu → 301 vers la version canonique /loto/*
@app.get("/statistiques", include_in_schema=False)
async def redirect_statistiques(request: Request):
    return _redirect_301_keep_query(request, "/loto/statistiques")


@app.get("/simulateur", include_in_schema=False)
async def redirect_simulateur(request: Request):
    return _redirect_301_keep_query(request, "/loto/analyse")


@app.get("/exploration", include_in_schema=False)
async def redirect_exploration(request: Request):
    return _redirect_301_keep_query(request, "/loto")


# /loto/exploration servait loto.html en 200 (canonical /loto) → 301 (audit SEO 2026-06-10 #9)
@app.get("/loto/exploration", include_in_schema=False)
async def redirect_loto_exploration(request: Request):
    return _redirect_301_keep_query(request, "/loto")


# Anciennes URLs /ui/*.html → routes propres
@app.get("/ui/launcher.html", include_in_schema=False)
async def redirect_ui_launcher():
    return RedirectResponse(url="/", status_code=301)


@app.get("/ui/loto.html", include_in_schema=False)
async def redirect_ui_loto():
    return RedirectResponse(url="/loto", status_code=301)


@app.get("/ui/simulateur.html", include_in_schema=False)
async def redirect_ui_simulateur():
    return RedirectResponse(url="/loto/analyse", status_code=301)


@app.get("/ui/statistiques.html", include_in_schema=False)
async def redirect_ui_statistiques():
    return RedirectResponse(url="/loto/statistiques", status_code=301)


# Anciennes URLs internes → redirections 301 (SEO: éviter les 404)
@app.get("/loto/accueil", include_in_schema=False)
async def redirect_loto_accueil(request: Request):
    return _redirect_301_keep_query(request, "/accueil")


@app.get("/loto/historique", include_in_schema=False)
async def redirect_loto_historique(request: Request):
    return _redirect_301_keep_query(request, "/historique")


@app.get("/loto/chatbot", include_in_schema=False)
async def redirect_loto_chatbot(request: Request):
    return _redirect_301_keep_query(request, "/loto")


@app.get("/loto/pronostics", include_in_schema=False)
async def redirect_loto_pronostics(request: Request):
    return _redirect_301_keep_query(request, "/loto")


@app.get("/euromillions/accueil", include_in_schema=False)
async def redirect_em_accueil(request: Request):
    return _redirect_301_keep_query(request, "/euromillions")


@app.get("/euromillions/chatbot", include_in_schema=False)
async def redirect_em_chatbot(request: Request):
    return _redirect_301_keep_query(request, "/euromillions")
