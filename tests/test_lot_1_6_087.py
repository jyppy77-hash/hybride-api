"""Lot 1.6.087 (audit P1 du 20/12, décisions Jyppy D1 à D7 du 20/12) — étoile EM précise, libellés FR hors FR.

T-P1  étoile précise citée (6 langues) : aucune intention de classement ni de catégorie (raccourci étoiles,
      motifs génériques) ; vrais classements, comparaisons, boules et Loto inchangés ; pipeline complet :
      Phase 1 avec get_numero_stats(N, "etoile"), étoile 13 → OOR.
T-P6  FR « le N en étoile » et NL « N als ster » → (N, "etoile") ; hors plage → étoile hors plage, jamais
      la boule N ; témoins boule, grille, dates.
T-P4  lignes « libellé interne FR : valeur » retirées si la langue est connue et ≠ fr (texte entier et flux,
      invariant flux == texte entier à toute coupure, sans fuite transitoire) ; FR et langue absente
      inchangés ; branchement dans stream_and_respond et call_gemini_and_respond.
T-V   version.
A bis (20/12) : journal P4 sans valeur (A1), même normalisation tête de flux / décision (A2), ligne D8 entre
      une ligne P4 et « Type » (A3), non-flux entièrement filtré → repli (A4), langue normalisée (A5), relance
      stricte (C1), témoins P6 génération / grille / comparaison / bornes, banc 2 variante C, témoin « chacune ».
A ter (20/12) : _extract_forced_numbers lit « le N en étoile » / « N als ster » comme une étoile imposée, en EM
      seulement (générations W1, W2, W2-NL en Phase G seule) ; Loto et formes existantes inchangés.
Phrases synthétiques uniquement.
"""
import contextlib
import json
import logging
import os
import random
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google.genai import errors as genai_errors

with patch.dict(os.environ, {"DB_PASSWORD": "fake", "DB_USER": "test", "DB_NAME": "testdb"}):
    import services.chat_pipeline_gemini as cpg
    from services.base_chat_utils import (
        _INTERNAL_TAGS_PATTERNS, _RAWLINE_HOLD_CAP, StreamBuffer, _clean_response, _fr_label_may_be,
        _fr_labels_active, _strip_fr_label_lines,
    )
    from services.gemini import stream_gemini_chat
    from services.chat_detectors import _detect_requete_complexe
    from services.chat_detectors_em_intent import (
        _cited_star_number, _detect_grille_em, _detect_numero_em, _detect_numero_em_hors_fr,
        _detect_out_of_range_em, _detect_requete_complexe_em,
    )

ROOT = Path(__file__).resolve().parent.parent

# ═══════════════════════════════════════════════════════════════════════
# T-P1 — détecteur
# ═══════════════════════════════════════════════════════════════════════

_STAR_CITED = [
    ("nl", "Hoe vaak is ster 4 getrokken?"),
    ("nl", "Hoe vaak is de ster 4 getrokken bij EuroMillions ?"),
    ("nl", "Is ster 4 een van de meest getrokken sterren?"),
    ("nl", "Hoe vaak is de 4 als ster getrokken?"),
    ("fr", "Quelle est la fréquence de l'étoile 4 ?"),
    ("fr", "L'étoile 4 fait-elle partie du top ?"),
    ("fr", "L'étoile 4 est-elle parmi les plus sorties ?"),
    ("en", "What is the frequency of star 4?"),
    ("en", "Which stats does star 4 have?"),
    ("en", "Is star 4 in the top 5 by frequency?"),
    ("de", "Wie häufig kam Stern 4?"),
    ("de", "Welche Häufigkeit hat Stern 4?"),
    ("de", "Gehört Stern 4 zu den häufigsten Sternen?"),
    ("es", "¿Cuál es la frecuencia de la estrella 4?"),
    ("es", "¿Está la estrella 4 entre las cinco más frecuentes?"),
    ("pt", "Quais são as estatísticas da estrela 4?"),
]

_STAR_RANKINGS = [
    ("Welke ster is het vaakst getrokken?", "frequence_desc", 5),
    # « 4 sterren / 4 stars / 4 estrellas » : limite 5 (_extract_top_n ne lit pas cette forme — antérieur, hors lot)
    ("Welke 4 sterren zijn het vaakst getrokken?", "frequence_desc", 5),
    ("Quelles étoiles sont les moins sorties ?", "frequence_asc", 5),
    ("Quelle est l'étoile la plus sortie ?", "frequence_desc", 5),
    ("Which 4 stars were drawn most often?", "frequence_desc", 5),
    ("Welche Sterne wurden am häufigsten gezogen?", "frequence_desc", 5),
    ("¿Cuáles son las 4 estrellas más frecuentes?", "frequence_desc", 5),
    ("Quais são as estrelas mais sorteadas?", "frequence_desc", 5),
]


@pytest.mark.parametrize("lang,msg", _STAR_CITED)
def test_p1_star_cited_has_no_ranking_intent(lang, msg):
    assert _cited_star_number(msg) == 4
    assert _detect_requete_complexe_em(msg) is None


@pytest.mark.parametrize("msg,tri,limit", _STAR_RANKINGS)
def test_p1_true_star_rankings_unchanged(msg, tri, limit):
    intent = _detect_requete_complexe_em(msg)
    assert intent == {"type": "classement", "tri": tri, "limit": limit, "num_type": "etoile"}
    assert _cited_star_number(msg) is None


@pytest.mark.parametrize("msg,expected", [
    ("compare le 3 et le 9 étoile", {"type": "comparaison", "num1": 3, "num2": 9, "num_type": "etoile"}),
    ("Is number 7 among the most drawn numbers?",
     {"type": "classement", "tri": "frequence_desc", "limit": 5, "num_type": "boule"}),
    ("Quels sont les numéros les plus sortis ?",
     {"type": "classement", "tri": "frequence_desc", "limit": 5, "num_type": "boule"}),
])
def test_p1_comparisons_and_balls_unchanged(msg, expected):
    assert _detect_requete_complexe_em(msg) == expected


def test_p1_loto_untouched():
    assert _detect_requete_complexe("Quels sont les numéros les plus sortis ?")["type"] == "classement"


@pytest.mark.parametrize("msg,expected", [
    ("Hoe vaak is ster 13 getrokken?", 13),
    ("étoile 0", 0),
    ("Which stars were drawn most often in the last 4 draws?", None),
    ("Welke 4 sterren zijn het vaakst getrokken?", None),
    ("le 22 avec l'étoile 3 ?", 3),
    ("le 15 en étoile", 15),
])
def test_p1_cited_star_number(msg, expected):
    assert _cited_star_number(msg) == expected


# ═══════════════════════════════════════════════════════════════════════
# T-P6 — « le N en étoile » / « N als ster »
# ═══════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("msg", ["Le 4 en étoile, il sort souvent ?", "Combien de fois le 4 en étoile est-il sorti ?",
                                 "le 4 en etoile ?"])
def test_p6_fr_le_n_en_etoile(msg):
    assert _detect_numero_em(msg) == (4, "etoile")


def test_p6_nl_n_als_ster():
    msg = "Hoe vaak is de 4 als ster getrokken?"
    assert _detect_numero_em(msg) == (4, "etoile")
    assert _detect_numero_em_hors_fr(msg) == (4, "etoile")


@pytest.mark.parametrize("msg,num", [("le 15 en étoile", 15), ("Hoe vaak is de 13 als ster getrokken?", 13)])
def test_p6_out_of_range_is_star_never_ball(msg, num):
    assert _detect_numero_em(msg) == (None, None)
    assert _detect_out_of_range_em(msg) == (num, "etoile_high")


@pytest.mark.parametrize("msg,expected", [
    ("la boule 4", (4, "boule")),
    ("le 4", (4, "boule")),
    ("Le 4 est-il sorti ?", (4, "boule")),
    ("Combien de fois l'étoile 4 est sortie ?", (4, "etoile")),
    ("le 22 avec l'étoile 3 ?", (3, "etoile")),
])
def test_p6_witnesses_unchanged(msg, expected):
    assert _detect_numero_em(msg) == expected


def test_p6_grid_and_dates_unchanged():
    assert _detect_grille_em("3 15 22 41 48 étoiles 2 et 9") == ([3, 15, 22, 41, 48], [2, 9])
    assert _detect_numero_em("le tirage du 4 en étoile du 12/12/2025") == (4, "etoile")
    assert _detect_out_of_range_em("le 4 en étoile") == (None, None)


# ═══════════════════════════════════════════════════════════════════════
# T-P1 — pipeline complet (harnais de test_lot_1_6_080._d2_route, données factices)
# ═══════════════════════════════════════════════════════════════════════

_STAR_FREQ = {1: 120, 2: 126, 3: 130, 4: 101, 5: 119, 6: 116, 7: 118, 8: 135, 9: 124, 10: 127, 11: 128, 12: 117}


def _stats(num, typ):
    return {"numero": num, "type": typ, "frequence_totale": _STAR_FREQ.get(num, 150) if typ == "etoile" else 150,
            "total_tirages": 1964, "pourcentage_apparition": "5,1 %", "derniere_sortie": "2026-12-15",
            "ecart_actuel": 2, "ecart_moyen": 6.1, "classement": 12, "classement_sur": 12 if typ == "etoile" else 50,
            "categorie": "neutre", "periode": "2004-02-13 au 2026-12-18"}


_TOP5 = {"items": [{"numero": n, "frequence": _STAR_FREQ[n], "ecart_actuel": 3, "categorie": "neutre"}
                   for n in (8, 3, 11, 10, 2)],
         "total_tirages": 1964, "periode": "2004-02-13 au 2026-12-18"}


async def _route(msg, lang):
    mod = "services.chat_pipeline_em"

    async def _tirage(target):
        return {"date": date(2026, 12, 15), "boules": [3, 12, 14, 17, 37], "etoiles": [3, 12]}

    async def _numstats(num, typ, *a, **k):
        return _stats(num, typ)

    with contextlib.ExitStack() as st:
        st.enter_context(patch("services.chat_pipeline._get_draw_count", new_callable=AsyncMock, return_value=1964))
        st.enter_context(patch(f"{mod}.load_prompt_em", return_value="sys"))
        st.enter_context(patch(f"{mod}._get_prochain_tirage_em", new_callable=AsyncMock, return_value="[P]"))
        st.enter_context(patch(f"{mod}._get_tirage_data_em", side_effect=_tirage))
        st.enter_context(patch(f"{mod}._generate_sql_em", new_callable=AsyncMock, return_value="NO_SQL"))
        classement = st.enter_context(patch(f"{mod}.get_classement_numeros", new_callable=AsyncMock,
                                            return_value=_TOP5))
        stats = st.enter_context(patch(f"{mod}.get_numero_stats", side_effect=_numstats))
        for fn in ("get_comparaison_numeros", "get_pair_correlations", "analyze_grille_for_chat",
                   "get_comparaison_with_period", "get_numeros_par_categorie", "get_triplet_correlations",
                   "get_star_pair_correlations", "get_single_pair", "get_single_star_pair",
                   "get_grid_numbers_stats"):
            st.enter_context(patch(f"{mod}.{fn}", new_callable=AsyncMock, return_value=None))
        from services.chat_pipeline_em import _prepare_chat_context_em as prep
        early, ctx = await prep(msg, [], "euromillions", MagicMock(), lang=lang)
    return early, ctx, classement, stats


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,msg", _STAR_CITED + [("fr", "Combien de fois le 4 en étoile est-il sorti ?"),
                                                    ("fr", "Le 4 en étoile, il sort souvent ?")])
async def test_p1_pipeline_lands_in_phase1_with_star_stats(lang, msg):
    early, ctx, classement, stats = await _route(msg, lang)
    assert early is None
    meta = ctx["_chat_meta"]
    assert meta["phase"] == "1"
    assert stats.call_args.args == (4, "etoile")
    assert classement.call_count == 0
    context = meta["enrichment_context"]
    assert "[DONNÉES TEMPS RÉEL — CHIFFRES EXACTS - Numéro étoile 4]" in context
    assert "Fréquence totale : 101 apparitions" in context
    assert "[CLASSEMENT" not in context


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,msg", [("nl", "Welke ster is het vaakst getrokken?"),
                                      ("fr", "Quelles étoiles sont les moins sorties ?"),
                                      ("en", "Which 4 stars were drawn most often?")])
async def test_p1_pipeline_true_rankings_stay_phase3(lang, msg):
    early, ctx, classement, stats = await _route(msg, lang)
    assert early is None and ctx["_chat_meta"]["phase"] == "3"
    assert classement.call_args.args[0] == "etoile"
    assert stats.call_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,msg", [("nl", "Hoe vaak is ster 13 getrokken?"), ("fr", "le 15 en étoile")])
async def test_p1_pipeline_out_of_range_star(lang, msg):
    early, ctx, classement, stats = await _route(msg, lang)
    assert early is not None and early["source"] == "hybride_oor"
    assert classement.call_count == 0 and stats.call_count == 0


# ═══════════════════════════════════════════════════════════════════════
# T-P4 — filtre de sortie (texte entier)
# ═══════════════════════════════════════════════════════════════════════

_BLOC = ("Numéro : 4\nType : étoile\nFréquence : 110\nDernière apparition : 31/02/2026\nÉcart actuel : 7\n"
         "Catégorie : NEUTRE\nRang : 8\nPourcentage : 7,9 %")
_PHRASE = "Ster 4 is 110 keer getrokken."


@pytest.mark.parametrize("lang", ["nl", "en", "de", "es", "pt"])
def test_p4_block_removed_outside_fr(lang):
    assert _clean_response(_BLOC + "\n\n" + _PHRASE, out_lang=lang) == _PHRASE


@pytest.mark.parametrize("lang", ["fr", "FR", None, ""])
def test_p4_fr_and_absent_lang_unchanged(lang):
    text = _BLOC + "\n\n" + _PHRASE
    assert _clean_response(text, out_lang=lang) == text
    assert _clean_response(text) == text


@pytest.mark.parametrize("lang,left,intrus,right", [
    ("nl", "Dit zijn de gegevens.", "Catégorie : chaude", "Categorie: warm"),
    ("en", "Here are the results.", "Fréquence : 98", "Frequency: 98"),
    ("de", "Hier sind die Daten.", "Dernière apparition : 18/12/2026", "Letzte Ziehung: 18.12.2026"),
    ("es", "Estos son los datos.", "Écart actuel : 7", "Frecuencia: 98"),
    ("pt", "Eis os resultados.", "Numéro : 4", "Categoria: quente"),
])
def test_p4_astra_table(lang, left, intrus, right):
    assert _clean_response(left + "\n" + intrus + "\n" + right, out_lang=lang) == left + "\n" + right
    assert _clean_response(left + "\n" + right, out_lang=lang) == left + "\n" + right


@pytest.mark.parametrize("line", [
    "Categorie: warm", "Categoria: quente", "Categoría: alta", "Type: star", "Rang: 8", "Frequency: 98",
    "Letzte Ziehung: 18.12.2026", "The label “Fréquence : 98” is French.", "Fréquence : means frequency in French.",
    "Frequence : 98", "Fréquences : 98", "Catégorie : warm", "Dernière apparition : il y a 7 tirages",
    "Pourcentage : 7,9",
])
def test_p4_lines_kept(line):
    text = "Intro.\n" + line + "\nOutro."
    assert _clean_response(text, out_lang="nl") == text


@pytest.mark.parametrize("line", [
    "Fréquence\u00a0: 98", "Fréquence\u202f: 98", "Fréquence: 98", "**Fréquence :** 98", "**Fréquence** : 98",
    "**Fréquence : 98**", "- Fréquence : 98", "* Fréquence : 98", "• Fréquence : 98", "Fréquence : 98 fois (5,0 %)",
    "FRÉQUENCE : 98", "Dernière apparition : vendredi 18 décembre 2026", "Dernière apparition : 2026-12-18",
    "Pourcentage : 7,9\u202f%", "Fre\u0301quence : 98",
])
def test_p4_variants_removed(line):
    assert _clean_response("Intro.\n" + line + "\nOutro.", out_lang="en") == "Intro.\nOutro."


def test_p4_ambiguous_labels_only_right_after_a_removed_line():
    assert _strip_fr_label_lines("Type : étoile\nNuméro : 4\nRang : 8\nTekst.", "nl") == "Type : étoile\nTekst."
    assert _strip_fr_label_lines("Numéro : 4\n\nRang : 8\nTekst.", "nl") == "\nRang : 8\nTekst."
    assert _strip_fr_label_lines("Fréquence : 98\nTekst.\nType : étoile", "nl") == "Tekst.\nType : étoile"


def test_p4_lock_of_58_untouched():
    import re
    assert not any(re.search(p, "Fréquence : 98") for p in _INTERNAL_TAGS_PATTERNS)


def test_p4_long_line_never_held_past_cap():
    assert not _fr_label_may_be("Fréquence :" + "a" * (_RAWLINE_HOLD_CAP - 11), False)
    assert _fr_label_may_be("Fréquence :" + "a" * (_RAWLINE_HOLD_CAP - 12), False)
    assert not _fr_label_may_be("Type :", False) and _fr_label_may_be("Type :", True)


# ═══════════════════════════════════════════════════════════════════════
# T-P4 — flux == texte entier (toute coupure, partitions aléatoires, aucune fuite transitoire)
# ═══════════════════════════════════════════════════════════════════════

_STREAM_TEXTS = [
    ("nl", _BLOC + "\n\n" + _PHRASE),
    ("nl", _BLOC.replace("\n", "\r\n") + "\r\n\r\n" + _PHRASE),
    ("nl", _BLOC),
    ("nl", _BLOC + "\n"),
    ("en", "Here are the results.\nFréquence : 98\nFrequency: 98"),
    ("en", "Intro.\n**Fréquence :** 98\n- Numéro : 4\nType : étoile\nOutro."),
    ("de", "Hier sind die Daten.\nDernière apparition : 18/12/2026\nLetzte Ziehung: 18.12.2026"),
    ("pt", "Numéro : 4\n\nRang : 8\nTexto."),
    ("es", "Intro.\nFre\u0301quence : 98\nÉcart actuel : 7"),
    ("nl", "Intro.\nfrequence: 98 | ecart: 4\nFréquence : 98\n[DONNÉES TEMPS RÉEL]\nOutro."),
    ("nl", "Intro.\nFréquence :" + "a" * (_RAWLINE_HOLD_CAP - 11) + "\nOutro."),
    ("fr", _BLOC + "\n\n" + _PHRASE),
    (None, _BLOC + "\n\n" + _PHRASE),
]


def _stream(chunks, lang, expected):
    buf = StreamBuffer(out_lang=lang)
    out = ""
    for c in chunks:
        out += buf.add_chunk(c)
        assert expected.startswith(out)  # aucune fuite transitoire
    out += buf.flush()
    return out


@pytest.mark.parametrize("lang,text", _STREAM_TEXTS)
def test_p4_stream_equals_whole_every_cut(lang, text):
    expected = _clean_response(text, out_lang=lang)
    assert _stream([text], lang, expected) == expected
    assert _stream(list(text), lang, expected) == expected
    for i in range(1, len(text)):
        assert _stream([text[:i], text[i:]], lang, expected) == expected


@pytest.mark.parametrize("lang,text", _STREAM_TEXTS)
def test_p4_stream_equals_whole_random_partitions(lang, text):
    rng = random.Random(87087)
    expected = _clean_response(text, out_lang=lang)
    for _ in range(200):
        cuts = sorted(rng.sample(range(1, len(text)), rng.randint(1, 12)))
        parts = [text[a:b] for a, b in zip([0] + cuts, cuts + [len(text)])]
        assert _stream(parts, lang, expected) == expected


def test_p4_stream_truncated_drops_held_line():
    buf = StreamBuffer(out_lang="nl")
    out = buf.add_chunk("Tekst.\nFréquence : 1")
    out += buf.flush(truncated=True)
    assert out == "Tekst."


# ═══════════════════════════════════════════════════════════════════════
# T-P4 — branchement dans chat_pipeline_gemini (flux et non-flux)
# ═══════════════════════════════════════════════════════════════════════

def _ctx(lang):
    return {"system_prompt": "sys", "contents": [{"role": "user", "parts": [{"text": "q"}]}], "mode": "chat",
            "insult_prefix": "", "history": [], "lang": lang, "_http_client": MagicMock(), "gem_api_key": "",
            "_chat_meta": None, "_strict_hallucination_block": False}


def _breaker():
    b = MagicMock()
    b.state = "closed"
    b.OPEN = "open"
    return b


async def _fake_stream(*args, **kwargs):
    for part in ("Numéro : 4\nFréq", "uence : 110\nÉcart actuel : 7\n\n", _PHRASE):
        yield part


async def _stream_text(lang):
    with patch("services.chat_pipeline_gemini.log_from_meta"):
        events = [json.loads(ev[len("data: "):]) async for ev in cpg.stream_and_respond(
            _ctx(lang), "FB", "[T]", "em", lang, "msg", "page", "chat", stream_fn=_fake_stream)]
    return "".join(e.get("chunk", "") for e in events if e.get("source") == "gemini")


@pytest.mark.asyncio
async def test_p4_stream_and_respond_passes_lang():
    assert _PHRASE == (await _stream_text("nl")).strip()
    assert "Fréquence : 110" in await _stream_text("fr")


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,removed", [("nl", True), ("fr", False)])
async def test_p4_call_gemini_and_respond_passes_lang(lang, removed):
    resp = MagicMock()
    resp.text = "Numéro : 4\nFréquence : 110\n\n" + _PHRASE
    resp.usage_metadata = MagicMock(prompt_token_count=10, candidates_token_count=5)
    client = MagicMock()
    client.aio.models.generate_content = AsyncMock(return_value=resp)
    with patch("services.chat_pipeline_gemini._get_client", return_value=client), \
         patch("services.chat_pipeline_gemini.log_from_meta"):
        out = await cpg.call_gemini_and_respond(_ctx(lang), "FB", "[T]", "em", lang, "msg", "page",
                                                breaker=_breaker())
    assert ("Fréquence : 110" not in out["response"]) is removed
    assert _PHRASE in out["response"]


# ═══════════════════════════════════════════════════════════════════════
# A bis — A1 journal sans valeur, A2 normalisation, A3 D8 + P4, A4 non-flux vide, A5 langue, C1 relance
# ═══════════════════════════════════════════════════════════════════════

def test_a1_log_has_label_and_lang_never_the_value(caplog):
    with caplog.at_level(logging.WARNING, logger="services.base_chat_utils"):
        _clean_response("Intro.\nFréquence : 110 fois (5,6 %)\nType : étoile\nOutro.", out_lang="nl")
        buf = StreamBuffer(out_lang="nl")
        buf.add_chunk("Intro.\nÉcart actuel : 7\n")
        buf.flush()
    msgs = [r.getMessage() for r in caplog.records if "French label line stripped" in r.getMessage()]
    assert msgs == ["French label line stripped: label=Fréquence lang=nl",
                    "French label line stripped: label=Type lang=nl",
                    "French label line stripped: label=Écart actuel lang=nl"]
    assert not any(v in m for m in msgs for v in ("110", "5,6", "étoile", ": 7"))


# A2 : İ turc (U+0130) dans le libellé — tête de flux et décision sur la même forme (NFD, casse ignorée)
_A2_TEXTS = [
    ("nl", "Intro.\nCatégor\u0130e : neutre\nOutro."),
    ("nl", "Catégor\u0130e : neutre"),
    ("nl", "Intro.\nFre\u0301quence : 98\nE\u0301cart actuel : 7\nOutro."),
    ("nl", "Intro.\nCATE\u0301GORIE : chaude\nRang : 3\nOutro."),
    ("en", "Intro.\n**Dernie\u0300re apparition :** 18/12/2026\nOutro."),
]

# A3 : ligne D8 entre une ligne P4 et « Type » (texte entier : _strip_markup → D8, puis P4 ; flux : idem)
_A3_TEXTS = [
    ("nl", "Fréquence : 110\nnum: 4 | freq: 110\nType : étoile"),
    ("nl", "Fréquence : 110\nnum: 4 | freq: 110\nType : étoile\nTekst."),
    ("nl", "Tekst.\r\nFréquence : 110\r\nnum: 4 | freq: 110\r\nRang : 8\r\nMeer tekst."),
]


def test_a2_turkish_dotted_i_kept_in_both_modes():
    assert _clean_response("Intro.\nCatégor\u0130e : neutre\nOutro.", out_lang="nl") == \
        "Intro.\nCatégor\u0130e : neutre\nOutro."
    assert _clean_response("Intro.\nCATE\u0301GORIE : chaude\nOutro.", out_lang="nl") == "Intro.\nOutro."


def test_a3_type_after_d8_line_removed_in_whole_text():
    assert _clean_response(_A3_TEXTS[0][1], out_lang="nl") == ""
    assert _clean_response(_A3_TEXTS[1][1], out_lang="nl") == "Tekst."
    assert _clean_response(_A3_TEXTS[2][1], out_lang="nl") == "Tekst.\r\nMeer tekst."


@pytest.mark.parametrize("lang,text", _A2_TEXTS + _A3_TEXTS)
def test_a2_a3_stream_equals_whole_every_cut(lang, text):
    expected = _clean_response(text, out_lang=lang)
    assert _stream([text], lang, expected) == expected
    assert _stream(list(text), lang, expected) == expected
    for i in range(1, len(text)):
        assert _stream([text[:i], text[i:]], lang, expected) == expected
    rng = random.Random(87087)
    for _ in range(200):
        cuts = sorted(rng.sample(range(1, len(text)), rng.randint(1, min(12, len(text) - 1))))
        parts = [text[a:b] for a, b in zip([0] + cuts, cuts + [len(text)])]
        assert _stream(parts, lang, expected) == expected


@pytest.mark.parametrize("lang,active", [("fr-FR", False), ("FR_fr", False), (" Fr ", False), ("fr", False),
                                         ("", False), (None, False), (" ", False), ("nl-NL", True), ("nl", True),
                                         ("en_GB", True)])
def test_a5_lang_normalised(lang, active):
    assert _fr_labels_active(lang) is active
    text = _BLOC + "\n\n" + _PHRASE
    assert (_clean_response(text, out_lang=lang) == _PHRASE) is active
    if not active:
        assert _clean_response(text, out_lang=lang) == text


async def _sync_answer(lang, text):
    resp = MagicMock()
    resp.text = text
    resp.usage_metadata = MagicMock(prompt_token_count=10, candidates_token_count=5)
    client = MagicMock()
    client.aio.models.generate_content = AsyncMock(return_value=resp)
    with patch("services.chat_pipeline_gemini._get_client", return_value=client), \
         patch("services.chat_pipeline_gemini.log_from_meta") as log:
        out = await cpg.call_gemini_and_respond(_ctx(lang), "FB", "[T]", "em", lang, "msg", "page",
                                                breaker=_breaker())
    return out, log


@pytest.mark.asyncio
async def test_a4_sync_fully_filtered_answer_gets_fallback():
    out, log = await _sync_answer("nl", _BLOC)
    assert out == {"response": "FB", "source": "fallback", "mode": "chat"}
    kw = log.call_args.kwargs
    assert kw["is_error"] is True and kw["error_detail"] == "NoChunks"
    assert log.call_args.args[4] == "FB"


@pytest.mark.asyncio
async def test_a4_sync_fr_fiche_unchanged():
    out, log = await _sync_answer("fr", _BLOC)
    assert out["source"] == "gemini" and out["response"] == _BLOC
    assert log.call_args.kwargs.get("error_detail") is None


def _vchunk(text):
    c = MagicMock()
    c.text = text
    c.candidates = []
    c.usage_metadata = MagicMock(prompt_token_count=100, candidates_token_count=5)
    return c


def _verr_429():
    e = genai_errors.ClientError.__new__(genai_errors.ClientError)
    Exception.__init__(e, "429 RESOURCE_EXHAUSTED: Resource exhausted. Please try again later.")
    e.code = 429
    e.status = "RESOURCE_EXHAUSTED"
    return e


async def _vgen(texts, exc=None):
    for t in texts:
        yield _vchunk(t)
    if exc is not None:
        raise exc


@pytest.mark.asyncio
async def test_c1_strict_truncation_retry_filters_fr_fiche():
    """Mode strict, 1re tentative tronquée (429 après émission) → _strict_truncation_retry (StreamBuffer(out_lang=
    lang)) : la fiche FR de la relance est retirée en nl, événement final normal (ni « interrupted », ni repli)."""
    client = MagicMock()
    client.aio.models.generate_content_stream = AsyncMock(side_effect=[
        _vgen(["Het nummer ", "35 is", " "], _verr_429()),
        _vgen(["Numéro : 4\nFréq", "uence : 110\nType : étoile\n\n", _PHRASE]),
    ])
    ctx = _ctx("nl")
    ctx["_strict_hallucination_block"] = True
    with patch("services.gemini._get_client", return_value=client), \
         patch("services.gemini.asyncio.sleep", new_callable=AsyncMock), \
         patch("services.chat_pipeline_gemini.asyncio.sleep", new_callable=AsyncMock), \
         patch("services.gemini.gemini_breaker", _breaker()), \
         patch("services.chat_pipeline_gemini.log_from_meta") as log:
        events = [json.loads(ev[len("data: "):]) async for ev in cpg.stream_and_respond(
            ctx, "FB", "[T]", "em", "nl", "msg", "page", "chat", stream_fn=stream_gemini_chat)]
    assert client.aio.models.generate_content_stream.call_count == 2
    assert "".join(e["chunk"] for e in events if e["source"] == "gemini") == _PHRASE
    assert events[-1]["is_done"] is True and events[-1]["source"] == "gemini"
    assert all("interrupted" not in e for e in events)
    assert log.call_args.kwargs["is_error"] is False and log.call_args.args[4] == _PHRASE


# ═══════════════════════════════════════════════════════════════════════
# A bis § 4 — témoins (pipeline complet, harnais _route, données factices)
# ═══════════════════════════════════════════════════════════════════════

_GEN_P6 = [("fr", "Génère une grille avec le 4 en étoile", [], [4]),
           ("fr", "génère une grille avec le 7, le 15 et le 4 en étoile", [7, 15], [4]),
           ("nl", "Genereer een combinatie met 7 en 15 en 4 als ster", [7, 15], [4]),
           ("fr", "génère une grille avec l'étoile 4", [], [4])]


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,msg,nums,stars", _GEN_P6)
async def test_w_generation_with_p6_star_stays_phase_g(lang, msg, nums, stars):
    """A ter (décision Jyppy du 20/12, Q1 option (a) restreinte à l'EM) : Phase G seule, ni Phase 1 ni SQL ;
    le moteur (mocké) reçoit l'étoile imposée, jamais la boule."""
    from services.chat_pipeline_em import _build_em_config
    cfg = _build_em_config()
    gen = AsyncMock(return_value={"grids": []})
    with patch(f"{cfg['gen_engine_module']}.generate_grids", gen), \
         patch("services.chat_pipeline_em._generate_sql_em", new_callable=AsyncMock, return_value="NO_SQL") as sql:
        early, ctx, classement, stats = await _route(msg, lang)
    assert early is None and ctx["_chat_meta"]["phase"] == "G"
    assert stats.call_count == 0 and classement.call_count == 0 and sql.call_count == 0
    kw = gen.call_args.kwargs
    assert kw["forced_nums"] == (nums or None)
    assert kw[cfg["gen_secondary_param"]] == stars


# ═══════════════════════════════════════════════════════════════════════
# A ter — _extract_forced_numbers : « le N en étoile » / « N als ster » en EM seulement
# ═══════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("msg,nums,stars", [
    ("Génère une grille avec le 4 en étoile", [], [4]),
    ("génère une grille avec le 7, le 15 et le 4 en étoile", [7, 15], [4]),
    ("Genereer een combinatie met 7 en 15 en 4 als ster", [7, 15], [4]),
    ("génère une grille avec le 4 en étoile et l'étoile 9", [], [4, 9]),
    ("génère une grille avec l'étoile 9 et le 4 en étoile", [], [9, 4]),
    ("génère une grille avec le 4 en étoile et le 9 en étoile", [], [4, 9]),
    ("génère une grille avec le 1 en étoile", [], [1]),
    ("génère une grille avec le 12 en étoile", [], [12]),
    # formes EM existantes : inchangées (valeurs de HEAD)
    ("génère une grille avec l'étoile 4", [], [4]),
    ("génère une grille avec les étoiles 3 et 9", [], [3, 9]),
    ("génère une grille avec étoiles 3 et 3", [], [3, 3]),
    ("generate a grid with star 5", [], [5]),
    ("génère une grille avec le 7 et étoile 2", [7], [2]),
    ("génère 3 grilles avec le 22 et l'étoile 3", [22], [3]),
    ("genereer een combinatie met 7 en ster 4", [7], [4]),
    ("génère une grille avec le 7, le 15 et le 4", [7, 15, 4], []),
])
def test_ater_forced_star_after_number_em(msg, nums, stars):
    from services.base_chat_detect_generation import _extract_forced_numbers
    assert _extract_forced_numbers(msg, game="em") == {"forced_nums": nums, "forced_chance": None,
                                                       "forced_etoiles": stars, "error": None}


@pytest.mark.parametrize("msg,error", [
    ("Génère une grille avec le 15 en étoile", "Étoile hors plage (1-12) : 15"),
    ("Genereer een combinatie met 13 als ster", "Étoile hors plage (1-12) : 13"),
    ("génère une grille avec le 0 en étoile", "Étoile hors plage (1-12) : 0"),
    ("génère une grille avec le 4 en étoile, le 9 en étoile et l'étoile 3", "Maximum 2 étoiles imposées, 3 demandées"),
])
def test_ater_forced_star_after_number_errors_never_ball(msg, error):
    from services.base_chat_detect_generation import _extract_forced_numbers
    forced = _extract_forced_numbers(msg, game="em")
    assert forced["error"] == error and forced["forced_nums"] == []


@pytest.mark.parametrize("msg,expected", [
    ("génère une grille avec le 4 en étoile", {"forced_nums": [4], "forced_chance": None}),
    ("10 12 29 34 46 et 8 etoile au loto", {"forced_nums": [], "forced_chance": None}),
    ("génère une grille avec le 7 et le 4 en chance", {"forced_nums": [7], "forced_chance": 4}),
    ("génère une grille avec le 7 et l'étoile 4", {"forced_nums": [7], "forced_chance": None}),
    ("Genereer een combinatie met 7 en 15 en 4 als ster", {"forced_nums": [7, 15, 4], "forced_chance": None}),
])
def test_ater_loto_unchanged(msg, expected):
    """Loto : valeurs de HEAD (sonde s41 sur copieH) — « étoile » y désigne le numéro Chance (G8), hors lot."""
    from services.base_chat_detect_generation import _extract_forced_numbers
    assert _extract_forced_numbers(msg, game="loto") == {**expected, "forced_etoiles": [], "error": None}


@pytest.mark.asyncio
async def test_ater_generation_star_out_of_range_goes_oor():
    early, ctx, classement, stats = await _route("Génère une grille avec le 15 en étoile", "fr")
    assert early is not None and early["source"] == "hybride_oor" and stats.call_count == 0


@pytest.mark.asyncio
async def test_w_grid_check_with_p6_stars_phase_unchanged():
    early, ctx, classement, stats = await _route("Vérifie 3 15 22 41 48 avec le 4 en étoile et le 9 en étoile", "fr")
    assert early is None and ctx["_chat_meta"]["phase"] == "SQL"  # même phase qu'avant le lot (HEAD : SQL)
    assert stats.call_count == 0 and classement.call_count == 0


@pytest.mark.asyncio
async def test_w_compare_ball_and_p6_star_recorded():
    early, ctx, classement, stats = await _route("Compare la boule 22 et le 4 en étoile", "fr")
    assert early is None and ctx["_chat_meta"]["phase"] == "1"
    assert stats.call_args.args == (4, "etoile")


@pytest.mark.asyncio
@pytest.mark.parametrize("msg,phase,num", [("le -4 en étoile", "OOR", None), ("le 0 en étoile", "OOR", None),
                                           ("le 1 en étoile", "1", 1), ("le 12 en étoile", "1", 12),
                                           ("le 13 en étoile", "OOR", None)])
async def test_w_p6_bounds(msg, phase, num):
    early, ctx, classement, stats = await _route(msg, "fr")
    if phase == "OOR":
        assert early is not None and early["source"] == "hybride_oor" and stats.call_count == 0
    else:
        assert early is None and ctx["_chat_meta"]["phase"] == "1"
        assert stats.call_args.args == (num, "etoile")
    assert _detect_out_of_range_em("le 13 en étoile") == (13, "etoile_high")
    assert _detect_out_of_range_em("le 0 en étoile") == (0, "zero_neg")


@pytest.mark.asyncio
async def test_w_banc2_variant_c_star_in_top5_still_phase1():
    top = {"items": [{"numero": n, "frequence": 140 if n == 4 else _STAR_FREQ[n], "ecart_actuel": 3,
                      "categorie": "neutre"} for n in (4, 8, 3, 11, 10)],
           "total_tirages": 1964, "periode": "2004-02-13 au 2026-12-18"}
    with patch(f"{__name__}._TOP5", top):
        early, ctx, classement, stats = await _route("Hoe vaak is ster 4 getrokken?", "nl")
    assert early is None and ctx["_chat_meta"]["phase"] == "1"
    assert stats.call_args.args == (4, "etoile") and classement.call_count == 0
    assert "[CLASSEMENT" not in ctx["_chat_meta"]["enrichment_context"]


@pytest.mark.asyncio
async def test_w_each_star_witness_recorded():
    early, ctx, classement, stats = await _route("Hoe vaak is elke ster, ster 4 en ster 9, getrokken?", "nl")
    assert early is None and ctx["_chat_meta"]["phase"] == "P"  # paire d'étoiles (dette n° 1, comme C9)
    assert classement.call_count == 0


# ═══════════════════════════════════════════════════════════════════════
# T-V — version
# ═══════════════════════════════════════════════════════════════════════

def test_version_exact():
    from config.version import APP_VERSION, VERSION_DATE
    # 1.6.088 : version en plancher (comme les tests des lots precedents)
    assert tuple(int(p) for p in APP_VERSION.split(".")) >= (1, 6, 87)
    assert VERSION_DATE >= "2026-12-20"


def test_version_badges():
    from config.version import APP_VERSION
    for rel in ("ui/faq.html", "ui/accueil.html", "ui/templates/em/_footer.html"):
        assert f'<span class="app-version">v{APP_VERSION}</span>' in (ROOT / rel).read_text(encoding="utf-8")
