"""
Routes unifiees /api/{game}/... — Chat (hybride-chat, pitch-grilles)
Phase 10 — remplace la duplication api_chat.py / api_chat_em.py
"""

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from rate_limit import limiter
from config.games import ValidGame, get_config, get_chat_pipeline
from schemas import HybrideChatRequest, HybrideChatResponse, PitchGrillesRequest
from em_schemas import EMChatRequest, EMChatResponse, EMPitchGrillesRequest
from services.chat_rate_limit import check_chat_rate, get_rate_limit_message
from utils import classify_traffic_source, get_client_ip

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/{game}", tags=["Unified - Chat"])

# Shared SSE headers — imported by api_chat.py and api_chat_em.py
SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
    "Content-Encoding": "identity",
}


@router.post("/hybride-chat")
@limiter.limit("10/minute")
async def unified_hybride_chat(request: Request, game: ValidGame):
    cfg = get_config(game)
    pipeline = get_chat_pipeline(cfg)

    body = await request.json()

    client_ip = get_client_ip(request)
    allowed, retry_after = check_chat_rate(client_ip)
    if not allowed:
        lang = body.get("lang", "fr") or "fr"
        logger.warning("[CHAT_RATE_LIMIT] IP %s exceeded %d msg/h", client_ip, 70)
        return JSONResponse(status_code=429, content={
            "error": "rate_limit",
            "message": get_rate_limit_message(lang),
            "retry_after_seconds": retry_after,
        })

    traffic_source = classify_traffic_source(request)  # 1.6.077 — étiquette seule, jamais l'IP

    if game == ValidGame.loto:
        payload = HybrideChatRequest(**body)
        return StreamingResponse(
            pipeline.handle_chat_stream(
                payload.message,
                payload.history,
                payload.page,
                request.app.state.httpx_client,
                lang=payload.lang,  # F01: propagation lang comme EM
                traffic_source=traffic_source,
            ),
            media_type="text/event-stream",
            headers=SSE_HEADERS,
        )
    else:
        payload = EMChatRequest(**body)
        return StreamingResponse(
            pipeline.handle_chat_stream_em(
                payload.message,
                payload.history,
                payload.page,
                request.app.state.httpx_client,
                lang=payload.lang,
                traffic_source=traffic_source,
            ),
            media_type="text/event-stream",
            headers=SSE_HEADERS,
        )


@router.post("/pitch-grilles")
@limiter.limit("10/minute")
async def unified_pitch_grilles(request: Request, game: ValidGame):
    cfg = get_config(game)
    pipeline = get_chat_pipeline(cfg)

    body = await request.json()

    if game == ValidGame.loto:
        payload = PitchGrillesRequest(**body)
        result = await pipeline.handle_pitch(
            payload.grilles,
            request.app.state.httpx_client,
            lang=payload.lang if hasattr(payload, "lang") else "fr",
        )
    else:
        payload = EMPitchGrillesRequest(**body)
        result = await pipeline.handle_pitch_em(
            payload.grilles,
            request.app.state.httpx_client,
            lang=payload.lang if hasattr(payload, "lang") else "fr",
        )

    # 1.6.080 (D17, art. 50(2)) — pitchs rédigés par Gemini (cache compris) ⇔ success ; erreur → repli front.
    result["ai_generated"] = bool(result.get("success"))
    status = result.pop("status_code", 200)
    if status != 200:
        return JSONResponse(status_code=status, content=result)
    return JSONResponse(content=result)
