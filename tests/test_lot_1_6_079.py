"""Lot 1.6.079 (audit P1 du 30/11, décisions D1-D11).

T-A  flux interrompu après émission : mode normal (événement « interrupted ») / mode strict (relance encadrée
     ou repli) ; les 3 causes ; disjoncteur ; libellés du journal.
T-B  filtres de sortie : balise SQL longue, INDISPONIBLE, balises de contexte, balise coupée entre 2 morceaux.
T-C  lignes internes du bloc SQL (motif D8), rétention en flux, abandon sur troncature.
T-D  invariant flux == _clean_response(texte entier) : fuzz ≥ 400 textes, StreamBuffer + stream_and_respond
     (modes normal et strict).
T-E  TagLeak, préséance de log_from_meta, 5 valeurs Sql* de run_text_to_sql.
T-F  garde front (7 fichiers), cache-busters, version.
"""
import asyncio
from itertools import pairwise
import json
import logging
import os
import random
import re
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest
from google.genai import errors as genai_errors

with patch.dict(os.environ, {"DB_PASSWORD": "fake", "DB_USER": "test", "DB_NAME": "testdb"}):
    import services.base_chat_sql as bcs
    import services.chat_pipeline_gemini as cpg
    import services.chat_pipeline_shared as cps
    from db_cloudsql import ReadonlyPoolUnavailable
    from services.base_chat_utils import (
        _INTERNAL_TAGS_PATTERNS, _RAWLINE_HOLD_CAP, _SQL_V111_LINE, StreamBuffer, _clean_response,
        _has_tag_leak, _is_internal_line, _line_may_be_internal,
    )
    from services.gemini import stream_gemini_chat

ROOT = Path(__file__).resolve().parent.parent
LANGS = ("fr", "en", "es", "pt", "de", "nl")


# ═══════════════════════════════════════════════════════════════════════
# Doublures (schéma de tests/test_v143_stream_429_retry.py)
# ═══════════════════════════════════════════════════════════════════════

def _chunk(text):
    c = MagicMock()
    c.text = text
    c.candidates = []
    c.usage_metadata = MagicMock(prompt_token_count=100, candidates_token_count=5)
    return c


def _err_429():
    e = genai_errors.ClientError.__new__(genai_errors.ClientError)
    Exception.__init__(e, "429 RESOURCE_EXHAUSTED: Resource exhausted. Please try again later.")
    e.code = 429
    e.status = "RESOURCE_EXHAUSTED"
    return e


def _err_500():
    e = genai_errors.ServerError.__new__(genai_errors.ServerError)
    Exception.__init__(e, "500 INTERNAL: internal error")
    e.code = 500
    e.status = "INTERNAL"
    return e


_REAL_SLEEP = asyncio.sleep  # les tests patchent asyncio.sleep (module partagé) : la doublure garde le vrai


async def _gen(texts, exc=None, delay_before_last=0.0):
    for i, t in enumerate(texts):
        if delay_before_last and i == len(texts) - 1:
            await _REAL_SLEEP(delay_before_last)
        yield _chunk(t)
    if exc is not None:
        raise exc


def _client(side_effect):
    c = MagicMock()
    c.aio.models.generate_content_stream = AsyncMock(side_effect=side_effect)
    return c


def _breaker(states=None):
    b = MagicMock()
    if states is None:
        b.state = "closed"
    else:
        type(b).state = PropertyMock(side_effect=list(states))
    b.OPEN = "open"
    return b


def _ctx(strict=False, meta=None, lang="nl"):
    return {
        "system_prompt": "sys", "contents": [{"role": "user", "parts": [{"text": "q"}]}], "mode": "chat",
        "insult_prefix": "", "history": [], "lang": lang, "_http_client": MagicMock(), "gem_api_key": "",
        "_chat_meta": meta, "_strict_hallucination_block": strict,
    }


async def _run(ctx, side_effect, *, breaker=None, clock=None, lang="nl", real_breaker=False):
    """stream_and_respond avec le VRAI stream_gemini_chat (porte d'identité V143 active).

    real_breaker=True : aucune doublure du disjoncteur (objet réel services.gemini.gemini_breaker)."""
    client = _client(side_effect)
    patches = [
        patch("services.gemini._get_client", return_value=client),
        patch("services.gemini.asyncio.sleep", new_callable=AsyncMock),
        patch("services.chat_pipeline_gemini.asyncio.sleep", new_callable=AsyncMock),
        patch("services.chat_pipeline_gemini.log_from_meta"),
    ]
    if not real_breaker:
        patches.append(patch("services.gemini.gemini_breaker", breaker or _breaker()))
    if clock is not None:
        patches.append(patch("services.chat_pipeline_gemini._strict_retry_clock", side_effect=list(clock)))
    entered = [p.__enter__() for p in patches]
    try:
        events = []
        async for ev in cpg.stream_and_respond(ctx, "FB", "[T]", "em", lang, "msg", "page", "chat",
                                               stream_fn=stream_gemini_chat):
            events.append(json.loads(ev[len("data: "):]))
    finally:
        for p in reversed(patches):
            p.__exit__(None, None, None)
    return events, client, entered[2], entered[3]  # cpg sleep, log_from_meta


_TEXTS = ["Het nummer ", "35 is", " "]
_FULL = ["Het nummer 35 is het vaakst getrokken: 92 keer."]


# ═══════════════════════════════════════════════════════════════════════
# T-A — flux interrompu après émission
# ═══════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_ta_normal_mode_429_after_emission_interrupted_event():
    events, client, _, log = await _run(_ctx(), [_gen(_TEXTS, _err_429())])
    assert client.aio.models.generate_content_stream.call_count == 1  # aucune relance en mode normal
    assert [e["chunk"] for e in events[:-1]] == ["Het nummer ", "35 is", " "]
    assert events[-1] == {"chunk": "", "source": "gemini", "mode": "chat", "is_done": True, "interrupted": True,
                          "ai_generated": True}  # 1.6.080 (D17)
    assert all("interrupted" not in e for e in events[:-1])
    kw = log.call_args.kwargs
    assert kw["is_error"] is True and kw["error_detail"] == "StreamVertex429"
    # texte tronqué effectivement envoyé (= concaténation des morceaux), sans marqueur
    assert log.call_args.args[4] == "".join(e["chunk"] for e in events) == "Het nummer 35 is "


@pytest.mark.asyncio
async def test_ta_strict_mode_retry_ok_full_answer():
    events, client, sleep, log = await _run(_ctx(strict=True), [_gen(_TEXTS, _err_429()), _gen(_FULL)])
    assert client.aio.models.generate_content_stream.call_count == 2
    assert [e["source"] for e in events] == ["gemini", "gemini"]
    assert events[0]["chunk"] == _FULL[0] and events[-1]["is_done"] is True
    assert all("interrupted" not in e for e in events)
    kw = log.call_args.kwargs
    assert kw["is_error"] is False and kw.get("error_detail") is None
    assert log.call_args.args[4] == _FULL[0]  # journal = réponse de la relance
    sleep.assert_awaited_once()
    assert 2.0 <= sleep.await_args.args[0] <= 3.0  # 2 s + U(0, 1 s)


@pytest.mark.asyncio
@pytest.mark.parametrize("second", ["truncated_again", "429_before_chunk", "start_timeout", "empty"])
async def test_ta_strict_mode_retry_ko_fallback(second):
    seconds = {
        "truncated_again": _gen(["Autre "], _err_429()),
        "429_before_chunk": _err_429(),
        "start_timeout": asyncio.TimeoutError(),
        "empty": _gen([]),
    }
    events, client, _, log = await _run(_ctx(strict=True), [_gen(_TEXTS, _err_429()), seconds[second], _gen(_FULL)])
    # une seule relance au total ; la relance n'a ni relance V143 ni relance de démarrage
    assert client.aio.models.generate_content_stream.call_count == 2
    assert len(events) == 1 and events[0]["source"] == "fallback" and events[0]["is_done"] is True
    assert events[0]["chunk"] == cpg._NOCHUNKS_FALLBACK_I18N["nl"]
    kw = log.call_args.kwargs
    assert kw["is_error"] is True and kw["error_detail"] == "StreamVertex429"
    assert log.call_args.args[4] == cpg._NOCHUNKS_FALLBACK_I18N["nl"]


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", LANGS)
async def test_ta_strict_fallback_message_per_lang(lang):
    events, _, _, _ = await _run(_ctx(strict=True, lang=lang), [_gen(_TEXTS, _err_429()), _err_429()],
                                 clock=[0.0, 99.0], lang=lang)
    assert events[0]["chunk"] == cpg._NOCHUNKS_FALLBACK_I18N[lang]


@pytest.mark.asyncio
async def test_ta_strict_no_retry_when_breaker_open():
    # 1er état lu par stream_gemini_chat (fermé), puis par la relance (ouvert)
    events, client, sleep, log = await _run(_ctx(strict=True), [_gen(_TEXTS, _err_429()), _gen(_FULL)],
                                            breaker=_breaker(["closed", "open"]))
    assert client.aio.models.generate_content_stream.call_count == 1
    sleep.assert_not_awaited()
    assert events[0]["source"] == "fallback" and log.call_args.kwargs["error_detail"] == "StreamVertex429"


@pytest.mark.asyncio
async def test_ta_strict_no_retry_when_breaker_opens_during_backoff():
    events, client, sleep, _ = await _run(_ctx(strict=True), [_gen(_TEXTS, _err_429()), _gen(_FULL)],
                                          breaker=_breaker(["closed", "closed", "open"]))
    assert client.aio.models.generate_content_stream.call_count == 1
    sleep.assert_awaited_once()
    assert events[0]["source"] == "fallback"


@pytest.mark.asyncio
@pytest.mark.parametrize("elapsed,retried", [(9.9, True), (10.0, False), (25.0, False)])
async def test_ta_strict_time_cap(elapsed, retried):
    events, client, _, _ = await _run(_ctx(strict=True), [_gen(_TEXTS, _err_429()), _gen(_FULL)],
                                      clock=[0.0, elapsed])
    assert client.aio.models.generate_content_stream.call_count == (2 if retried else 1)
    assert events[0]["source"] == ("gemini" if retried else "fallback")


def test_ta_time_cap_value():
    assert cpg._STRICT_RETRY_TIME_CAP == 10.0
    assert (cpg._STRICT_RETRY_BACKOFF_BASE, cpg._STRICT_RETRY_JITTER_MAX) == (2.0, 1.0)


@pytest.mark.asyncio
@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("cause,expected", [("429", "StreamVertex429"), ("500", "StreamVertexError"),
                                            ("timeout", "StreamTimeout")])
async def test_ta_three_causes(strict, cause, expected):
    if cause == "timeout":
        first = _gen(["Het nummer ", "35 is", "never"], delay_before_last=0.2)
    else:
        first = _gen(_TEXTS, _err_429() if cause == "429" else _err_500())
    with patch("services.gemini._INTER_CHUNK_TIMEOUT", 0.05):
        events, _, _, log = await _run(_ctx(strict=strict), [first, _err_429()], clock=[0.0, 1.0])
    kw = log.call_args.kwargs
    assert kw["is_error"] is True and kw["error_detail"] == expected
    if strict:
        assert [e["source"] for e in events] == ["fallback"]
    else:
        assert events[-1].get("interrupted") is True


async def _collect(gen):
    return [c async for c in gen]


@pytest.mark.asyncio
@pytest.mark.parametrize("cause,expected", [("429", "StreamVertex429"), ("500", "StreamVertexError"),
                                            ("timeout", "StreamTimeout")])
async def test_ta_generator_truncation_never_success(cause, expected):
    if cause == "timeout":
        first = _gen(["a", "b"], delay_before_last=0.2)
    else:
        first = _gen(["a"], _err_429() if cause == "429" else _err_500())
    box = {}
    br = _breaker()
    with patch("services.gemini._get_client", return_value=_client([first])), \
         patch("services.gemini.gemini_breaker", br), \
         patch("services.gemini._INTER_CHUNK_TIMEOUT", 0.05), \
         patch("services.gemini.asyncio.sleep", new_callable=AsyncMock):
        chunks = await _collect(stream_gemini_chat(MagicMock(), "", "s", [], max_retries=2, failure_box=box))
    assert chunks == ["a"]
    assert box == {"truncated": expected}  # « cause » réservée aux échecs sans morceau émis
    br._record_failure.assert_called_once()
    br._record_success.assert_not_called()


@pytest.mark.asyncio
async def test_ta_generator_zero_chunk_causes_unchanged():
    box = {}
    with patch("services.gemini._get_client", return_value=_client([_err_500()])), \
         patch("services.gemini.gemini_breaker", _breaker()):
        assert await _collect(stream_gemini_chat(MagicMock(), "", "s", [], failure_box=box)) == []
    assert box == {"cause": "VertexError"}


@pytest.mark.asyncio
async def test_ta_start_timeout_retries_param():
    for n, calls in ((1, 2), (0, 1)):
        client = _client([asyncio.TimeoutError(), asyncio.TimeoutError()])
        with patch("services.gemini._get_client", return_value=client), \
             patch("services.gemini.gemini_breaker", _breaker()), \
             patch("services.gemini.asyncio.sleep", new_callable=AsyncMock):
            with pytest.raises(asyncio.TimeoutError):
                await _collect(stream_gemini_chat(MagicMock(), "", "s", [], start_timeout_retries=n))
        assert client.aio.models.generate_content_stream.call_count == calls


@pytest.mark.asyncio
async def test_ta_log_labels(caplog):
    with caplog.at_level(logging.INFO):
        await _run(_ctx(), [_gen(_TEXTS, _err_429())])
    msgs = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("[STREAM] Gemini 429 ResourceExhausted — truncated") for m in msgs)
    assert not any("— fallback" in m for m in msgs)
    assert any("[STREAM] truncated (StreamVertex429) — interrupted event sent" in m for m in msgs)
    caplog.clear()
    with caplog.at_level(logging.INFO):
        await _run(_ctx(), [_err_429(), _err_429(), _err_429()])  # aucun morceau : repli réel
    msgs = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("[STREAM] Gemini 429 ResourceExhausted — fallback") for m in msgs)
    caplog.clear()
    with caplog.at_level(logging.INFO):
        await _run(_ctx(strict=True), [_gen(_TEXTS, _err_500()), _gen(_FULL)])
    msgs = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("[STREAM] Gemini SDK error ServerError — truncated") for m in msgs)
    assert any("[STREAM] truncated → retry OK" in m for m in msgs)
    caplog.clear()
    with caplog.at_level(logging.INFO):
        await _run(_ctx(strict=True), [_gen(_TEXTS, _err_429()), _err_429()])
    msgs = [r.getMessage() for r in caplog.records]
    assert any("[STREAM] truncated (StreamVertex429) — fallback" in m for m in msgs)


@pytest.mark.asyncio
async def test_ta_custom_stream_fn_unchanged():
    """stream_fn de test (signature historique) : aucune boîte d'échec, comportement inchangé."""
    async def _fake(*a, **k):
        yield "Le 7."
    with patch("services.chat_pipeline_gemini.log_from_meta") as log:
        events = [json.loads(e[6:]) async for e in cpg.stream_and_respond(
            _ctx(), "FB", "[T]", "loto", "fr", "m", "p", "chat", stream_fn=_fake)]
    assert events[-1] == {"chunk": "", "source": "gemini", "mode": "chat", "is_done": True,
                          "ai_generated": True}  # 1.6.080 (D17)
    assert log.call_args.kwargs["is_error"] is False


# ═══════════════════════════════════════════════════════════════════════
# T-B — filtres de sortie des balises (D7)
# ═══════════════════════════════════════════════════════════════════════

_LEAK_FORMS = {
    "F1": ("[RÉSULTAT SQL — CHIFFRES EXACTS, NE PAS MODIFIER]\nnum: 35 | freq: 92\n[/RÉSULTAT SQL]\n"
           "The most drawn number is 35, with 92 appearances!", "The most drawn number is 35, with 92 appearances!"),
    "F2": ("[RÉSULTAT SQL — CHIFFRES EXACTS, NE PAS MODIFIER]\nnum: 35 | freq: 92\nThe number 35 is the champion.",
           "The number 35 is the champion."),
    "F3": ("num: 35 | freq: 92\nNumber 35 has come out 92 times!", "Number 35 has come out 92 times!"),
    "F4": ("(UN tirage par ligne — ne JAMAIS coller deux tirages sur la même ligne)\nDraw 1.", "Draw 1."),
    "F5": ("... (25 résultats au total, 20 premiers affichés)\nHere are the draws.", "Here are the draws."),
    "F6": ("[RÉSULTAT SQL]\nAucun résultat trouvé pour cette requête.", "Aucun résultat trouvé pour cette requête."),
    "F7": ("[RÉSULTAT SQL — INDISPONIBLE]\nCalcul momentanément impossible.", "Calcul momentanément impossible."),
    "F8": ("[SQL RESULT] num: 35 | freq: 92", ""),
}


def _stream(chunks, *, truncated=False):
    buf = StreamBuffer()
    return "".join(buf.add_chunk(c) for c in chunks) + buf.flush(truncated=truncated)


@pytest.mark.parametrize("form", sorted(_LEAK_FORMS))
def test_tb_leak_forms(form):
    text, expected = _LEAK_FORMS[form]
    assert _clean_response(text) == expected
    assert _stream([text]) == _stream(list(text)) == expected


_CONTEXT_TAGS = [
    "[RESULTADO SORTEO — NO ENCONTRADO]", "[RESULTADO SORTEIO — NÃO ENCONTRADO]",
    "[RESULTADO SORTEO — ERROR]", "[RESULTADO SORTEIO — ERRO]",
    "[CONTEXTE TIRAGE À VENIR]", "[UPCOMING DRAW CONTEXT]", "[CONTEXTO SORTEO PRÓXIMO]",
    "[CONTEXTO SORTEIO PRÓXIMO]", "[KONTEXT BEVORSTEHENDE ZIEHUNG]", "[CONTEXT AANSTAANDE TREKKING]",
    "[CONTEXTE PAS DE TIRAGE CE JOUR]", "[NO DRAW THIS DAY CONTEXT]", "[CONTEXTO SIN SORTEO ESE DÍA]",
    "[CONTEXTO SEM SORTEIO NESTE DIA]", "[KONTEXT KEINE ZIEHUNG AN DIESEM TAG]",
    "[CONTEXT GEEN TREKKING OP DEZE DAG]",
    "[AVERTISSEMENT — DONNÉE UNIQUE]", "[WARNING — SINGLE DATA POINT]", "[ADVERTENCIA — DATO ÚNICO]",
    "[AVISO — DADO ÚNICO]", "[WARNUNG — EINZELNE DATEN]", "[WAARSCHUWING — ENKEL GEGEVEN]",
    "[AVERTISSEMENT : les numéros du tirage du 3 mars 2025 ne sont pas disponibles. NE PAS inventer de numéros.]",
    "[ERREUR GÉNÉRATION HYBRIDE]", "[HYBRIDE GENERATION ERROR]", "[ERROR GENERACIÓN HYBRIDE]",
    "[ERRO GERAÇÃO HYBRIDE]", "[FEHLER HYBRIDE-GENERIERUNG]", "[FOUT HYBRIDE-GENERATIE]",
    "[ERREUR GÉNÉRATION]",
    "[CONTEXTE GÉOGRAPHIQUE EUROMILLIONS]", "[EUROMILLIONS GEOGRAPHIC CONTEXT]",
    "[CONTEXTO GEOGRÁFICO EUROMILLIONS]", "[EUROMILLIONS GEOGRAFISCHER KONTEXT]",
    "[EUROMILLIONS GEOGRAFISCHE CONTEXT]", "[CONTEXTE PÉDAGOGIQUE — BIAIS STATISTIQUES]",
    "[LANGUE — RÈGLE OBLIGATOIRE]", "[RAPPEL CRITIQUE — ANTI-RE-PRÉSENTATION]",
]


@pytest.mark.parametrize("tag", _CONTEXT_TAGS)
def test_tb_context_tags_stripped(tag):
    text = f"Bonjour. {tag}\nLe 7 est sorti 98 fois."
    expected = "Bonjour. \nLe 7 est sorti 98 fois."
    assert _clean_response(text) == expected
    assert _stream(list(text)) == expected


def test_tb_context_tags_are_really_injected():
    """Chaque balise retenue existe telle quelle dans le code qui construit le contexte Gemini (V4)."""
    src = "".join((ROOT / p).read_text(encoding="utf-8") for p in (
        "services/chat_pipeline_shared.py", "services/chat_detectors_em_guardrails.py",
        "services/stats_analysis.py", "services/base_chat_sql.py"))
    for tag in _CONTEXT_TAGS:
        head = tag.split("]")[0]
        if head.startswith("[AVERTISSEMENT :"):
            head = "[AVERTISSEMENT : les numéros du tirage du"
        assert head in src, tag
    for tag in ("[RÉSULTAT SQL — CHIFFRES EXACTS, NE PAS MODIFIER]", "[RÉSULTAT SQL — INDISPONIBLE]"):
        assert tag in src


@pytest.mark.parametrize("cut", range(1, len("[RÉSULTAT SQL — CHIFFRES EXACTS, NE PAS MODIFIER]")))
def test_tb_long_sql_tag_split_between_chunks(cut):
    tag = "[RÉSULTAT SQL — CHIFFRES EXACTS, NE PAS MODIFIER]"
    text = "Voici. " + tag + " Le 35 domine."
    pos = len("Voici. ") + cut
    assert _stream([text[:pos], text[pos:]]) == _clean_response(text) == "Voici. Le 35 domine."


def test_tb_factual_tags_still_mirrored():
    """L5-F02 : chaque _FACTUAL_TAGS garde un motif miroir (le motif SQL élargi couvre toujours l'exemplaire)."""
    assert any(re.search(p, "[RÉSULTAT SQL]") for p in _INTERNAL_TAGS_PATTERNS)
    assert any(re.search(p, "[RÉSULTAT SQL — CHIFFRES EXACTS, NE PAS MODIFIER]") for p in _INTERNAL_TAGS_PATTERNS)


# ═══════════════════════════════════════════════════════════════════════
# T-C — lignes internes du bloc SQL (D8)
# ═══════════════════════════════════════════════════════════════════════

_POSITIVE = [
    "num: 35 | freq: 92", "numero: 7 | sorties: 131", "nb_sorties: 12 | boule: 4",
    "COUNT(*): 42 | etoile_1: 3", "num: 35 | freq: 92 | ecart: 4", "  num: 35  |  freq: 92  ",
    "pct: 12,5 | moy: 3.75", "fréquence: 98 | numéro: 7", "a: 1 | b: 2 | c: 3 | d: 4 | e: 5 | f: 6 | g: 7",
]
_NEGATIVE = [
    "Le 35 | le 92 : deux chiffres", "Top 5 : 35 (92 sorties) | 12 (90 sorties)",
    "num: trente-cinq | freq: 92", "| num | freq |", "|---|---|", "| 35 | 92 |", "num: 35",
    "Fréquence : 92 fois | écart : 4", "num : 35 | freq : 92", "Number 35: 92 times | not a row",
    "", "num: 35 |", "num: 35 | freq:", "x" * 300,
    "k" * 65 + ": 1 | freq: 2",  # C8 — clé de 65 caractères (> 64, longueur max d'un identifiant MySQL)
]


@pytest.mark.parametrize("line", _POSITIVE)
def test_tc_positive_lines(line):
    assert _is_internal_line(line)
    assert _clean_response(f"Intro.\n{line}\nSuite.") == "Intro.\nSuite."
    assert _stream(list(f"Intro.\n{line}\nSuite.")) == "Intro.\nSuite."


@pytest.mark.parametrize("line", _NEGATIVE)
def test_tc_negative_lines_untouched(line):
    assert not _is_internal_line(line)
    text = f"Intro.\n{line}\nSuite."
    assert _clean_response(text) == _stream(list(text))
    if line.strip():
        assert line.strip() in _clean_response(text)


def test_tc_cap_lines_never_internal():
    long_row = " | ".join(f"k{i}: {i}" for i in range(40))
    assert len(long_row) >= _RAWLINE_HOLD_CAP and not _is_internal_line(long_row)
    text = f"A.\n{long_row}\nB."
    assert _stream(list(text)) == _clean_response(text) == text


def test_tc_prefix_check_is_superset():
    rng = random.Random(1679)
    keys = ["num", "freq", "numero", "COUNT(*)", "nb_sorties", "fréquence", "e1"]
    for _ in range(300):
        segs = [f"{rng.choice(keys)}:{' ' * rng.randint(0, 2)}{rng.randint(0, 999)}"
                + (f"{rng.choice('.,')}{rng.randint(0, 99)}" if rng.random() < 0.3 else "")
                for _ in range(rng.randint(2, 5))]
        line = " " * rng.randint(0, 2) + (" " * rng.randint(0, 2) + "|" + " " * rng.randint(0, 2)).join(segs)
        assert _is_internal_line(line), line
        for k in range(len(line) + 1):
            assert _line_may_be_internal(line[:k]), (line, k)


def test_tc_retention_and_release():
    buf = StreamBuffer()
    assert buf.add_chunk("Intro.\nnum: 35 | fr") == "Intro."
    assert buf.add_chunk("eq: 92\nLe 35 domine.") == "\nLe 35 domine."
    assert buf.flush() == ""
    buf = StreamBuffer()
    assert buf.add_chunk("Le 35 domine. ") == "Le 35 domine. "  # prose : aucune rétention
    buf = StreamBuffer()
    assert buf.add_chunk("Bonjour") == ""          # un seul mot : peut encore être une clé
    assert buf.add_chunk(" !") == "Bonjour !"      # libéré dès la fin du mot


def test_tc_drop_on_truncation():
    buf = StreamBuffer()
    assert buf.add_chunk("Intro.\nnum: 35 | freq: 9") == "Intro."
    assert buf.flush(truncated=True) == ""  # ligne retenue abandonnée, jamais libérée
    buf = StreamBuffer()
    buf.add_chunk("Intro.\nnum: 35 | freq: 9")
    assert buf.flush() == ""  # fin normale : ligne complète interne → retirée
    buf = StreamBuffer()
    buf.add_chunk("Intro.\nnum: 35 | fr")
    assert buf.flush() == "\nnum: 35 | fr"  # fin normale : ligne non interne → libérée


def test_tc_sql_block_internal_texts_match_formatter():
    rows = [{"num": i, "freq": 100 - i} for i in range(1, 26)]
    block = bcs._format_sql_result(rows)
    assert _SQL_V111_LINE in block.split("\n")
    assert "... (25 résultats au total, 20 premiers affichés)" in block.split("\n")
    assert _clean_response(block) == ""  # balises + 20 lignes + consigne + compteur : rien ne reste
    assert _stream(list(block)) == ""
    assert _has_tag_leak(block)


# ═══════════════════════════════════════════════════════════════════════
# T-D — invariant flux == texte entier (fuzz)
# ═══════════════════════════════════════════════════════════════════════

_PIECES = [
    "Le 7 est sorti 98 fois.", "Number 35 came out 92 times! 🔥", "Bonne question !", "Je suis HYBRIDE, l'assistant.",
    "I'm HYBRIDE, your assistant.", "Ik ben de assistent van LotoIA.", "num: 35 | freq: 92", "numero: 7 | sorties: 131",
    "[RÉSULTAT SQL — CHIFFRES EXACTS, NE PAS MODIFIER]", "[/RÉSULTAT SQL]", "[RÉSULTAT SQL]",
    "[RÉSULTAT SQL — INDISPONIBLE]", "[UPCOMING DRAW CONTEXT]", "[DONNÉES TEMPS RÉEL — Numéro 7]",
    _SQL_V111_LINE, "... (25 résultats au total, 20 premiers affichés)", "Top 5 : 35 (92) | 12 (90)",
    "Voici [lien] utile.", "a: 1 | b: x", "COUNT(*): 4 | e1: 2", "  ", "Fréquence : 92", "Bonjour",
    "Le 35 | le 92", "pct: 12,5 | moy: 3.75", "Écart : 12.",
]
_SEPS = ["\n", "\n\n", " ", "", "\n\n\n", " \n"]


def _fuzz_texts(n, seed):
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        parts = []
        for _ in range(rng.randint(1, 8)):
            parts.append(rng.choice(_PIECES))
            parts.append(rng.choice(_SEPS))
        out.append("".join(parts))
    return out


def _random_split(text, rng):
    if len(text) < 2:
        return [text]
    cuts = sorted(rng.sample(range(1, len(text)), rng.randint(1, min(12, len(text) - 1))))
    bounds = [0, *cuts, len(text)]
    return [text[a:b] for a, b in pairwise(bounds)]


def test_td_fuzz_streambuffer_400():
    rng = random.Random(791)
    texts = _fuzz_texts(450, 1679)
    for text in texts:
        expected = _clean_response(text)
        assert _stream(list(text)) == expected, text
        for _ in range(3):
            chunks = _random_split(text, rng)
            assert _stream(chunks) == expected, chunks


@pytest.mark.asyncio
@pytest.mark.parametrize("strict", [False, True])
async def test_td_fuzz_stream_and_respond_400(strict):
    rng = random.Random(792 + strict)
    for text in _fuzz_texts(420, 2679 + strict):
        chunks = _random_split(text, rng)

        async def _fake(*a, _c=chunks, **k):
            for c in _c:
                yield c
        with patch("services.chat_pipeline_gemini.log_from_meta"):
            events = [json.loads(e[6:]) async for e in cpg.stream_and_respond(
                _ctx(strict=strict), "FB", "[T]", "em", "en", "m", "p", "chat", stream_fn=_fake)]
        # 1.6.087 (D3) : attendu calculé à langue égale (décision Jyppy du 20/12)
        expected = _clean_response(text, out_lang="en")
        if not expected:
            assert [e["source"] for e in events] == ["fallback"]  # aucun texte : repli « NoChunks » existant
            continue
        shown = "".join(e["chunk"] for e in events if e["source"] == "gemini")
        assert shown == expected, (strict, chunks)


# ═══════════════════════════════════════════════════════════════════════
# T-E — TagLeak, préséance, Sql*
# ═══════════════════════════════════════════════════════════════════════

def test_te_has_tag_leak():
    assert _has_tag_leak("[RÉSULTAT SQL — CHIFFRES EXACTS, NE PAS MODIFIER]\nx")
    assert _has_tag_leak("[RÉSULTAT SQL — INDISPONIBLE]")
    assert _has_tag_leak("Intro\nnum: 35 | freq: 92\nfin")
    assert not _has_tag_leak("[RÉSULTAT SQL]\nLe 7.")  # forme courte nue : déjà filtrée avant 1.6.079
    assert not _has_tag_leak("Le 35 | le 92")
    assert not _has_tag_leak("")


def _meta(**kw):
    return {"t0": 0.0, "lang": "en", **kw}


@pytest.mark.parametrize("is_error,detail,sql_cause,leak,expected", [
    (False, None, None, True, "TagLeak"),
    (False, None, "SqlExecError", True, "SqlExecError"),
    (False, None, "SqlVertex429", False, "SqlVertex429"),
    (True, "StreamVertex429", "SqlExecError", True, "StreamVertex429"),
    (True, "EchoedFallback", None, True, "EchoedFallback"),
    (False, None, None, False, None),
])
def test_te_precedence(is_error, detail, sql_cause, leak, expected):
    with patch("services.chat_pipeline_gemini.log_chat_exchange") as lce:
        cpg.log_from_meta(_meta(sql_error_cause=sql_cause), "em", "en", "q", "r",
                          is_error=is_error, error_detail=detail, tag_leak=leak)
    assert lce.call_args.kwargs["error_detail"] == expected
    assert lce.call_args.kwargs["is_error"] is is_error


@pytest.mark.asyncio
@pytest.mark.parametrize("strict", [False, True])
async def test_te_tag_leak_end_to_end(strict, caplog):
    async def _fake(*a, **k):
        yield "[RÉSULTAT SQL — CHIFFRES EXACTS, NE PAS MODIFIER]\nnum: 35 | freq: 92\n"
        yield "The most drawn number is 35."
    with patch("services.chat_pipeline_gemini.log_from_meta") as log, caplog.at_level(logging.WARNING):
        events = [json.loads(e[6:]) async for e in cpg.stream_and_respond(
            _ctx(strict=strict), "FB", "[T]", "em", "en", "m", "p", "chat", stream_fn=_fake)]
    assert "".join(e["chunk"] for e in events) == "The most drawn number is 35."
    assert log.call_args.kwargs["tag_leak"] is True and log.call_args.kwargs["is_error"] is False
    assert any("[STREAM] tag leak filtered" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_te_no_tag_leak_on_clean_answer():
    async def _fake(*a, **k):
        yield "The most drawn number is 35."
    with patch("services.chat_pipeline_gemini.log_from_meta") as log:
        [e async for e in cpg.stream_and_respond(_ctx(), "FB", "[T]", "em", "en", "m", "p", "chat", stream_fn=_fake)]
    assert log.call_args.kwargs["tag_leak"] is False


async def _sql_run(*, gen=None, gen_exc=None, gen_box_cause=None, exec_rows=None, exec_exc=None):
    async def _generate(msg, http, key, **kw):
        if gen_box_cause:
            kw["failure_box"]["cause"] = gen_box_cause
        if gen_exc:
            raise gen_exc
        return gen

    async def _execute(sql):
        if exec_exc:
            raise exec_exc
        return exec_rows

    box = {}
    ctx, sql, status = await cps.run_text_to_sql(
        "combien de fois le 7 en 2024", MagicMock(), "", [], generate_sql_fn=_generate,
        validate_sql_fn=lambda s: True, ensure_limit_fn=lambda s: s, execute_sql_fn=_execute,
        format_result_fn=bcs._format_sql_result, max_per_session=10, log_prefix="[T]", force_sql=True,
        has_data_signal_fn=lambda m: True, continuation_mode=False, enrichment_context="", lang="en",
        failure_box=box)
    return status, box.get("cause")


@pytest.mark.asyncio
@pytest.mark.parametrize("kw,expected", [
    ({"gen": "SELECT 1 FROM tirages", "exec_rows": None}, "SqlExecError"),
    ({"gen": None}, "SqlGenError"),
    ({"gen": None, "gen_box_cause": "SqlVertex429"}, "SqlVertex429"),
    ({"gen": "SELECT 1 FROM tirages", "exec_exc": ReadonlyPoolUnavailable("x")}, "SqlRoUnavailable"),
    ({"gen_exc": asyncio.TimeoutError()}, "SqlTimeout"),
    ({"gen_exc": RuntimeError("boom")}, "SqlError"),
])
async def test_te_sql_error_causes(kw, expected):
    status, cause = await _sql_run(**kw)
    assert status == "ERROR" and cause == expected


@pytest.mark.asyncio
async def test_te_sql_ok_no_cause():
    status, cause = await _sql_run(gen="SELECT 1 FROM tirages", exec_rows=[{"num": 7, "freq": 98}])
    assert status == "OK" and cause is None


# ═══════════════════════════════════════════════════════════════════════
# T-F — front (garde D6), cache-busters, version
# ═══════════════════════════════════════════════════════════════════════

_FRONT = [
    "ui/static/hybride-chatbot.js", "ui/static/hybride-chatbot-em.js",
    "ui/static/hybride-chatbot-em-de.js", "ui/static/hybride-chatbot-em-es.js",
    "ui/static/hybride-chatbot-em-nl.js", "ui/static/hybride-chatbot-em-pt.js",
    "ui/en/euromillions/static/hybride-chatbot-em-en.js",
]


@pytest.mark.parametrize("rel", _FRONT)
def test_tf_front_guard(rel):
    src = (ROOT / rel).read_text(encoding="utf-8").replace("\r\n", "\n")
    assert src.count("var interrupted = false;") == 1
    assert src.count("if (evt.interrupted) interrupted = true;") == 1
    guard = src.index("if (!interrupted) {")
    block = src[guard:src.index("\n" + " " * 20 + "}\n", guard)]
    assert "chatHistory.push({ role: 'user', content: text });" in block
    assert "chatHistory.push({ role: 'assistant', content: botText });" in block
    assert "saveHistory();" in block
    assert src.index("if (evt.interrupted) interrupted = true;") < src.index("finalize();", src.index("evt.is_done"))
    assert "LI.chatbot_interrupted" not in src  # aucune nouvelle chaîne visible


def _tf_ver(text, path):
    vals = re.findall(re.escape(path) + r"\?v=([\d.]+)", text)
    assert len(vals) == 1, (path, vals)
    return tuple(int(p) for p in vals[0].split("."))


def test_tf_cache_busters():
    # 1.6.080 : valeurs passées en plancher (le lot 1.6.080, D17, monte ces 7 cache-busters).
    tpl = (ROOT / "config/templates.py").read_text(encoding="utf-8")
    assert _tf_ver(tpl, "/ui/en/euromillions/static/hybride-chatbot-em-en.js") >= (1, 4)
    for lang in ("es", "pt", "de", "nl"):
        assert _tf_ver(tpl, f"/ui/static/hybride-chatbot-em-{lang}.js") >= (1, 5)
    assert _tf_ver(tpl, "/ui/static/hybride-chatbot-em.js") >= (1, 5)
    for p in ("a-propos", "accueil", "faq", "hybride", "loto-ia", "loto", "news", "numeros-les-plus-sortis",
              "paires", "simulateur", "statistiques"):
        html = (ROOT / f"ui/{p}.html").read_text(encoding="utf-8")
        assert _tf_ver(html, "/ui/static/hybride-chatbot.js") >= (4, 6), p


def test_tf_version():
    from config.version import APP_VERSION, VERSION_DATE
    assert tuple(int(p) for p in APP_VERSION.split(".")) >= (1, 6, 79)
    assert VERSION_DATE >= "2026-11-30"
    pages = [f"ui/{p}.html" for p in (
        "a-propos", "accueil", "disclaimer", "faq", "historique", "hybride", "loto-ia", "loto", "mentions-legales",
        "methodologie", "moteur", "news", "numeros-les-plus-sortis", "politique-confidentialite",
        "politique-cookies", "simulateur", "statistiques")] + ["ui/templates/em/_footer.html"]
    for rel in pages:
        vals = re.findall(r'<span class="app-version">([^<]*)</span>', (ROOT / rel).read_text(encoding="utf-8"))
        assert vals == [f"v{APP_VERSION}"], rel


# ═══════════════════════════════════════════════════════════════════════
# Phase B — corrections C2, C5, C6, C7, C8
# ═══════════════════════════════════════════════════════════════════════

from services.circuit_breaker import GeminiCircuitBreaker, gemini_breaker_chat  # noqa: E402


def test_c2_real_breaker_is_the_chat_breaker():
    import services.gemini as gem
    assert gem.gemini_breaker is gemini_breaker_chat
    assert isinstance(gemini_breaker_chat, GeminiCircuitBreaker)


@pytest.mark.asyncio
async def test_c2_real_breaker_closed_retry_attempted():
    gemini_breaker_chat.force_close()
    try:
        events, client, _, log = await _run(_ctx(strict=True), [_gen(_TEXTS, _err_429()), _gen(_FULL)],
                                            real_breaker=True)
        assert client.aio.models.generate_content_stream.call_count == 2
        assert events[0]["source"] == "gemini" and events[0]["chunk"] == _FULL[0]
        assert log.call_args.kwargs["is_error"] is False
    finally:
        gemini_breaker_chat.force_close()


@pytest.mark.asyncio
async def test_c2_real_breaker_open_no_retry():
    """L'échec de la 1re tentative (troncature → _record_failure) atteint le seuil réel : disjoncteur OUVERT."""
    gemini_breaker_chat.force_close()
    try:
        gemini_breaker_chat._failure_count = gemini_breaker_chat._failure_threshold - 1  # attribut réel
        events, client, sleep, log = await _run(_ctx(strict=True), [_gen(_TEXTS, _err_429()), _gen(_FULL)],
                                                real_breaker=True)
        assert gemini_breaker_chat._state == GeminiCircuitBreaker.OPEN
        assert client.aio.models.generate_content_stream.call_count == 1  # pas de relance
        sleep.assert_not_awaited()
        assert [e["source"] for e in events] == ["fallback"]
        assert log.call_args.kwargs["error_detail"] == "StreamVertex429"
    finally:
        gemini_breaker_chat.force_close()
    assert gemini_breaker_chat.state == GeminiCircuitBreaker.CLOSED


@pytest.mark.asyncio
@pytest.mark.parametrize("unreadable", ["no_attributes", "no_open_constant", "state_raises"])
async def test_c2_unreadable_breaker_is_treated_as_open(unreadable, caplog):
    class _NoOpen:
        state = "closed"

    class _Raises:
        OPEN = "open"

        @property
        def state(self):
            raise RuntimeError("état illisible")

    obj = {"no_attributes": object(), "no_open_constant": _NoOpen(), "state_raises": _Raises()}[unreadable]
    stream = MagicMock()
    with patch("services.gemini.gemini_breaker", obj), \
         patch("services.chat_pipeline_gemini.asyncio.sleep", new_callable=AsyncMock) as sleep, \
         caplog.at_level(logging.WARNING):
        res = await cpg._strict_truncation_retry(_ctx(strict=True), stream, "fr", "chat", "[T]",
                                                 "StreamVertex429", 0.0)
    assert res is None
    stream.assert_not_called()
    sleep.assert_not_awaited()
    assert any("retry skipped: circuit state unreadable" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_c2_breaker_unreadable_after_backoff_end_to_end():
    """Lisible pour la 1re tentative et avant l'attente, illisible après l'attente : repli, aucune exception."""
    class _Flaky:
        OPEN = "open"

        def __init__(self):
            self.reads = 0
            self._record_failure = MagicMock()
            self._record_success = MagicMock()

        @property
        def state(self):
            self.reads += 1
            if self.reads >= 3:  # 1 : stream_gemini_chat ; 2 : avant l'attente ; 3 : après l'attente
                raise RuntimeError("illisible")
            return "closed"

    events, client, _, log = await _run(_ctx(strict=True), [_gen(_TEXTS, _err_429()), _gen(_FULL)],
                                        breaker=_Flaky())
    assert client.aio.models.generate_content_stream.call_count == 1
    assert [e["source"] for e in events] == ["fallback"]
    assert log.call_args.kwargs["is_error"] is True


_FRONT_GUARD_END = "\n" + " " * 20 + "}\n"


@pytest.mark.parametrize("rel", _FRONT)
def test_c5_sponsor_counter_inside_guard(rel):
    src = (ROOT / rel).read_text(encoding="utf-8").replace("\r\n", "\n")
    g = src.index("if (!interrupted) {")
    end = src.index(_FRONT_GUARD_END, g)
    inside = src[g:end]
    assert src.count("sponsorViews++;") == 1 and "sponsorViews++;" in inside
    assert "fetch('/api/sponsor/track'" in inside
    assert inside.index("saveHistory();") < inside.index("if (sponsorId) {")
    # l'extraction / le retrait de la balise [SPONSOR:…] reste hors garde (affichage inchangé)
    assert src.index("var sponsorId = extractSponsorId(botText);") < g


@pytest.mark.asyncio
async def test_c6_truncation_wins_over_cause_in_no_chunk_branch():
    """Branche « aucun morceau sorti du tampon » : truncated prime sur une cause présente."""
    async def _fake_stream(*a, failure_box=None, usage_box=None, **k):
        failure_box["cause"] = "Vertex429"
        failure_box["truncated"] = "StreamVertexError"
        yield "[RÉSULTAT SQL]"  # entièrement filtré : rien ne sort du tampon

    with patch("services.chat_pipeline_gemini.stream_gemini_chat", _fake_stream), \
         patch("services.chat_pipeline_gemini.log_from_meta") as log:
        events = [json.loads(e[6:]) async for e in cpg.stream_and_respond(
            _ctx(), "FB", "[T]", "em", "en", "m", "p", "chat", stream_fn=_fake_stream)]
    assert [e["source"] for e in events] == ["fallback"]
    assert log.call_args.kwargs["error_detail"] == "StreamVertexError"


@pytest.mark.asyncio
@pytest.mark.parametrize("first_cause,expected", [
    ("timeout", {"tokens_in": 200, "tokens_out": 10}),  # usage de la 1re tentative rempli (délai)
    ("429", {"tokens_in": 100, "tokens_out": 5}),       # 429 après émission : usage non rempli
    ("500", {"tokens_in": 100, "tokens_out": 5}),       # 5xx après émission : usage non rempli
])
async def test_c7_tokens_sum_after_strict_retry(first_cause, expected):
    if first_cause == "timeout":
        first = _gen(["Het nummer ", "35 is", "never"], delay_before_last=0.2)
    else:
        first = _gen(_TEXTS, _err_429() if first_cause == "429" else _err_500())
    with patch("services.gemini._INTER_CHUNK_TIMEOUT", 0.05):
        events, client, _, log = await _run(_ctx(strict=True), [first, _gen(_FULL)], clock=[0.0, 1.0])
    assert client.aio.models.generate_content_stream.call_count == 2
    kw = log.call_args.kwargs
    assert kw["is_error"] is False
    assert {"tokens_in": kw["tokens_in"], "tokens_out": kw["tokens_out"]} == expected


# C8 — blocs de code : le repli F05 (« bloc de code retiré + texte < 10 car. ») est évalué PAR MORCEAU dans
# StreamBuffer, sur le texte entier dans _clean_response (limite assumée depuis le 078). Ces textes ne vont
# donc pas dans le fuzz T-D : l'écart est documenté ici, cas par cas.
_F05 = "Je n'ai pas pu formuler une réponse claire. Peux-tu reformuler ta question ?"


def test_c8_codeblock_limit_documented():
    alone = "```python\nx = 1\n```"
    short_prose = "```python\nx = 1\n``` Ok."
    with_row = "```sql\nSELECT 1\n```\nnum: 35 | freq: 92"
    with_row_and_prose = "```python\nx = 1\n```\nnum: 35 | freq: 92\nLe 35 domine."
    # bloc seul, bloc + prose < 10 car. : texte entier == flux en 1 morceau ; caractère par caractère : écart (078)
    for t in (alone, short_prose):
        assert _clean_response(t) == _stream([t]) == _F05
        assert _stream(list(t)) == t  # par morceau, aucun bloc complet n'est jamais vu : rien n'est retiré
    # bloc + ligne interne seule : texte entier → repli F05 (texte vide après retrait de la ligne) ;
    # flux en 1 morceau → "" (F05 évalué avant le retrait de ligne). Écart nouveau du lot (B1, E2 du rapport).
    assert _clean_response(with_row) == _F05
    assert _stream([with_row]) == ""
    # bloc + ligne interne + prose : texte entier == flux en 1 morceau ; caractère par caractère : écart (078)
    assert _clean_response(with_row_and_prose) == _stream([with_row_and_prose]) == "Le 35 domine."
    assert _stream(list(with_row_and_prose)) == "```python\nx = 1\n```\nLe 35 domine."
