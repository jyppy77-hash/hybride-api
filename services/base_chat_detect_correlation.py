"""Base chat detectors — Correlation & ranking detection (game-agnostic).
Phase 3 (complex queries), Phase P (pairs/triplets), Phase P+ (co-occurrence N>3).
Split from base_chat_detect_intent.py (F05 V84)."""

import re
import random

from services.base_chat_detect_temporal import _mask_dates  # Lot phase P


# ────────────────────────────────────────────
# Phase 3 : Detection requete complexe
# ────────────────────────────────────────────

_TOP_N_PATTERNS = [
    r'\btop\s+(\d{1,2})\b',
    # FR: "les 10 plus", "les 10 premiers"
    r'\bles\s+(\d{1,2})\s+(?:plus|premiers?|derniers?|num[eé]ros?)\b',
    # EN: "the 10 most", "the 10 least"
    r'\bthe\s+(\d{1,2})\s+(?:most|least|numbers?)\b',
    # ES: "los 10 más", "los 10 números"
    r'\blos\s+(\d{1,2})\s+(?:m[aá]s|menos|n[uú]meros?)\b',
    # PT: "os 10 mais", "os 10 números"
    r'\bos\s+(\d{1,2})\s+(?:mais|menos|n[uú]meros?)\b',
    # DE: "die 10 häufigsten", "die 10 Zahlen"
    r'\bdie\s+(\d{1,2})\s+(?:h[aä]ufigsten|meisten|gr[oö][sß]ten|kleinsten|Zahlen)\b',
    # NL: "de 10 meest", "de 10 nummers"
    r'\bde\s+(\d{1,2})\s+(?:meest|minst|grootste|kleinste|nummers?)\b',
    # "donne-moi 10" / "give me 10" / "dame 10" / "dá-me 10" / "gib mir 10" / "geef me 10"
    r'\b(?:donne|give|dame|d[aá][\s-]me|gib|geef)[\w\s-]{0,10}?(\d{1,2})\b',
    # "10 numéros" / "10 numbers" / "10 números" / "10 Zahlen" / "10 nummers"
    r'\b(\d{1,2})\s+(?:num[eé]ros?|numbers?|n[uú]meros?|Zahlen|nummers?)\b',
]


def _extract_top_n(message: str, default: int = 5, max_n: int = 20) -> int:
    """Extract the requested top N from a message (multilingual). Default 5, max 20."""
    for pat in _TOP_N_PATTERNS:
        m = re.search(pat, message, re.IGNORECASE)
        if m:
            n = int(m.group(1))
            if 1 <= n <= max_n:
                return n
    return default


# Lot 1.6.080 bloc 1 (D2) — marqueur « moins » : il l'emporte sur les motifs DESC génériques
# (« quel est le numéro … », « ranking », raccourci étoiles EM). Partagé Loto + EM, 6 langues.
_LEAST_MARKER_RE = re.compile(
    # FR : moins sorti / fréquent / courant / tiré / présent / souvent, le plus rare, sort le moins
    r'\bmoins\s+(?:souvent\s+)?(?:fr[eé]quent|sorti|courant|tir[eé]|pr[eé]sent)'
    r'|\ble\s+moins\s+souvent\b'
    r'|\b(?:la|le|les)\s+plus\s+(?:rares?\b|rarement\b)'
    r'|\b(?:sort|sortent|sorti|sortie|sortis|sorties|tir[eé]e?s?)\s+le\s+moins\b'
    # EN : least drawn / common / frequent / often, fewest, rarest, drawn the least
    r'|\bleast\s+(?:often\b|drawn\b|common\b|frequent|picked\b|popular\b)'
    r'|\bfewest\b|\brarest\b'
    r'|\b(?:drawn|picked|appeared|appears|appear)\s+(?:the\s+)?least\b'
    # ES / PT : menos sorteado / frecuente / frequente / común / comum / salido / saído / veces / vezes
    r'|\bmenos\s+(?:sorteados?|sorteadas?|frecuentes?|frequentes?|comunes|com[uú]n|comuns?|'
    r'salid[oa]s?|sa[ií]d[oa]s?|veces|vezes)\b'
    r'|\b(?:sale|salen|sali[oó]|salido|sai|saem|saiu|sa[ií]do)\s+menos\b'
    r'|\b(?:m[aá]s|mais)\s+raros?\b'
    # DE : am seltensten / am wenigsten, seltenste(n), wenigsten gezogen
    r'|\bam\s+(?:seltensten|wenigsten)\b|\bseltenste[nrs]?\b|\bwenigsten?\s+gezogen'
    # NL : minst (getrokken / vaak / voorkomend), het minst, zeldzaamste
    r'|\bminst\b|\bzeldzaamste\b',
    re.IGNORECASE,
)

# Lot 1.6.080 bloc 1 (D2, A2-Q2) — classement « du plus au moins sorti » : les deux bornes, le plus
# fréquent d'abord → reste en DESC (décision Jyppy).
_RANGE_MOST_TO_LEAST_RE = re.compile(
    r'\bplus\s+(?:\w+\s+)?aux?\s+moins\b'
    r'|\bmost\s+(?:\w+\s+)?to\s+(?:the\s+)?least\b'
    r'|\bm[aá]s\s+(?:\w+\s+)?(?:a|al)\s+(?:los?\s+|las?\s+)?menos\b'
    r'|\bmais\s+(?:\w+\s+)?(?:ao|aos|para\s+os?|at[eé]\s+(?:aos?|os?))\s+menos\b'
    r'|\b(?:h[aä]ufigsten|meisten)\b.{0,30}?\b(?:bis|zu)\b.{0,15}?\b(?:seltensten|wenigsten)\b'
    r'|\b(?:meest|vaakst)\b.{0,30}?\b(?:naar|tot)\b.{0,15}?\bminst\b',
    re.IGNORECASE,
)


# ═══════════════════════════════════════════════════════
# Phase 3 — Base requête complexe (shared Loto + EM)
# F06 V83: factorised from chat_detectors + chat_detectors_em_intent
# ═══════════════════════════════════════════════════════

def _detect_requete_complexe_base(
    message: str, *,
    comp_re: list,
    cat_chaud_re: list,
    cat_froid_re: list,
    freq_desc_re: list,
    freq_asc_re: list,
    ecart_desc_re: list,
    ecart_asc_re: list,
    secondary_query_fn,
    secondary_type: str,
    primary_type: str,
    max_primary: int,
    max_secondary: int,
    star_freq_re: list | None = None,
) -> dict | None:
    """Detect complex queries: rankings, comparisons, hot/cold categories.

    Args:
        comp_re: compiled comparison patterns (each must capture 2 groups: num1, num2).
        cat_chaud_re / cat_froid_re: compiled hot/cold category patterns.
        freq_desc_re / freq_asc_re: compiled frequency ranking patterns.
        ecart_desc_re / ecart_asc_re: compiled gap ranking patterns.
        secondary_query_fn: callable(lower) → bool (e.g. _is_chance_query, _is_star_query).
        secondary_type: num_type for secondary numbers ("chance" or "etoile").
        primary_type: num_type for primary numbers ("principal" or "boule").
        max_primary: upper bound for primary numbers (49 Loto, 50 EM).
        max_secondary: upper bound for secondary numbers (10 Loto chance, 12 EM stars).
        star_freq_re: optional extra patterns for star-specific frequency (EM only).
    """
    lower = message.lower()

    # --- Comparaison ---
    for pat in comp_re:
        m = pat.search(lower)
        if m:
            n1, n2 = int(m.group(1)), int(m.group(2))
            is_secondary = secondary_query_fn(lower)
            if is_secondary and 1 <= n1 <= max_secondary and 1 <= n2 <= max_secondary:
                return {"type": "comparaison", "num1": n1, "num2": n2, "num_type": secondary_type}
            if 1 <= n1 <= max_primary and 1 <= n2 <= max_primary and n1 != n2:
                return {"type": "comparaison", "num1": n1, "num2": n2, "num_type": primary_type}

    # --- Catégorie chaud/froid ---
    if any(p.search(lower) for p in cat_chaud_re):
        num_type = secondary_type if secondary_query_fn(lower) else primary_type
        return {"type": "categorie", "categorie": "chaud", "num_type": num_type}

    if any(p.search(lower) for p in cat_froid_re):
        num_type = secondary_type if secondary_query_fn(lower) else primary_type
        return {"type": "categorie", "categorie": "froid", "num_type": num_type}

    # --- Classement ---
    limit = _extract_top_n(lower)
    is_secondary = secondary_query_fn(lower)
    num_type = secondary_type if is_secondary else primary_type

    # Lot 1.6.080 bloc 1 (D2) — « du plus au moins sorti » → DESC ; sinon un marqueur « moins »
    # l'emporte sur tout motif DESC (générique ou étoiles) → ASC.
    if _RANGE_MOST_TO_LEAST_RE.search(lower):
        return {"type": "classement", "tri": "frequence_desc", "limit": limit, "num_type": num_type}
    if _LEAST_MARKER_RE.search(lower):
        return {"type": "classement", "tri": "frequence_asc", "limit": limit, "num_type": num_type}

    # Star-specific frequency shortcut (EM only)
    if star_freq_re and is_secondary and any(p.search(lower) for p in star_freq_re):
        return {"type": "classement", "tri": "frequence_desc", "limit": limit, "num_type": secondary_type}

    if any(p.search(lower) for p in freq_desc_re):
        return {"type": "classement", "tri": "frequence_desc", "limit": limit, "num_type": num_type}

    if any(p.search(lower) for p in freq_asc_re):
        return {"type": "classement", "tri": "frequence_asc", "limit": limit, "num_type": num_type}

    if any(p.search(lower) for p in ecart_desc_re):
        return {"type": "classement", "tri": "ecart_desc", "limit": limit, "num_type": num_type}

    if any(p.search(lower) for p in ecart_asc_re):
        return {"type": "classement", "tri": "ecart_asc", "limit": limit, "num_type": num_type}

    return None


# ═══════════════════════════════════════════════════════
# Phase P — Détection paires / corrélations (6 langues)
# ═══════════════════════════════════════════════════════

_PAIRS_PATTERN = re.compile(
    # FR — termes techniques
    r'paires?|duo|ensemble|associ[eé]|combinaison.*fr[eé]quent|sortent.*ensemble|'
    r'num[eé]ros.*li[eé]s|co.?occurrence|corr[eé]lation|'
    # FR — formulations naturelles
    r'sort\w*\s+.*avec|avec\s+le\s+\d|accompagn|v(?:a|ont)\s+avec|[àa]\s+c[oô]t[eé]\s+du?\s+\d|'
    # EN — termes techniques
    r'\bpairs?\b|together|associated|combination.*frequent|numbers.*linked|co.?occurrence|correlation|'
    # EN — formulations naturelles
    r'comes?\s+with|goes?\s+with|alongside|appears?\s+next\s+to|'
    # ES — termes techniques + naturels
    r'parejas?|pares|juntos|asociados|combinaci[oó]n.*frecuente|'
    r'sale[ns]?\s+con|junto\s+(?:con|al)|acompa[ñn]a|'
    # PT — termes techniques + naturels
    r'duplas?|pares|associados|combina[çc][aã]o.*frequente|'
    r'sa(?:i|em)\s+com|junto\s+(?:com|ao)|acompanha|'
    # DE — termes techniques + naturels
    r'\bpaare?\b|zusammen|verbunden|kombination.*h[aä]ufig|'
    r'kommt?\s+.*\bmit\b|zusammen\s+mit|neben\s+de[rn]?\s+\d|begleitet|'
    # NL — termes techniques + naturels
    r'\bparen\b|\bsamen\b|verbonden|combinatie.*frequent|'
    r'komt?\s+.*\bmet\b|samen\s+met|naast\s+de?\s+\d|begeleidt',
    re.IGNORECASE
)


_EVEN_ODD_RE = re.compile(
    r'pairs?\s*(?:et|ou|/|)\s*impairs?|impairs?\s*(?:et|ou|/|)\s*pairs?'  # FR: "pairs et impairs", "pair/impair", "pairs impairs"
    r'|even\s+(?:and|or|/)\s+odd|odd\s+(?:and|or|/)\s+even'              # EN
    r'|pares?\s*(?:[ey]\s+)?[ií]mpares?|[ií]mpares?\s*(?:[ey]\s+)?pares?'  # ES/PT
    r'|gerade\s+(?:und|oder|/)\s+ungerade|ungerade\s+(?:und|oder|/)\s+gerade'  # DE
    r'|even\s+(?:en|of|/)\s+oneven|oneven\s+(?:en|of|/)\s+even',        # NL
    re.IGNORECASE,
)


def _detect_paires(message: str) -> bool:
    """Detecte si l'utilisateur demande les correlations de paires (6 langues)."""
    if _EVEN_ODD_RE.search(message):
        return False
    return bool(_PAIRS_PATTERN.search(message))


# ═══════════════════════════════════════════════════════
# Phase P — Détection triplets / corrélations de 3 (6 langues)
# ═══════════════════════════════════════════════════════

_TRIPLETS_PATTERN = re.compile(
    # FR — triplet, trio(s), combinaison de 3, 3 numéros ensemble
    r'triplet|trio(?:s|\b)|combinaison\s+de\s+3|3\s+num[eé]ros\s+ensemble|'
    r'sortent\s+ensemble.*\b3\b|group(?:e|ement)\s+de\s+3|'
    r'3\s+boules?\s+ensemble|trois\s+num[eé]ros|'
    # EN — triplet, combination of 3, 3 numbers together
    r'triplet|combination\s+of\s+3|3\s+numbers?\s+together|'
    r'group\s+of\s+3|three\s+numbers?|'
    # ES — triplete, trío(s), combinación de 3
    r'triplete|tr[ií]o(?:s|\b)|combinaci[oó]n\s+de\s+3|3\s+n[uú]meros?\s+juntos|'
    r'tres\s+n[uú]meros|'
    # PT — tripleto, trio, combinação de 3
    r'tripleto|combina[çc][aã]o\s+de\s+3|3\s+n[uú]meros?\s+juntos|'
    r'tr[eê]s\s+n[uú]meros|'
    # DE — Triplett, Dreiergruppe, Kombination von 3
    r'triplett|dreiergruppe|kombination\s+von\s+3|3\s+zahlen\s+zusammen|'
    r'drei\s+zahlen|'
    # NL — triplet, drietal, combinatie van 3
    r'drietal|combinatie\s+van\s+3|3\s+nummers?\s+samen|'
    r'drie\s+nummers',
    re.IGNORECASE
)


def _detect_triplets(message: str) -> bool:
    """Detecte si l'utilisateur demande les correlations de triplets (6 langues)."""
    return bool(_TRIPLETS_PATTERN.search(message))


# ═══════════════════════════════════════════════════════
# Lot phase P — Combinaison précise (paire / triplet / boule + chance)
# Extraction des numéros cités : la phase P calcule (paire) ou cède au SQL.
# N'utilise PAS _NUM_EXTRACT_RE (message assistant, bug P1-2 « 95/100 »).
# ═══════════════════════════════════════════════════════

# « combien de fois le 22 et le 10 ? » sans mot de paire → paire (décision Jyppy Q1)
_COMBO_COUNT_RE = re.compile(
    r'combien\s+de\s+fois|how\s+many\s+times|how\s+often|'
    r'cu[aá]ntas\s+veces|quantas\s+vezes|wie\s+oft|hoe\s+vaak|hoeveel\s+keer',
    re.IGNORECASE
)

# Nombres qui ne sont pas des numéros : score, %, top N, ordinaux, quantités
_COMBO_NOISE_RE = re.compile(
    r'\b\d+\s*/\s*100\b|'
    r'\b\d+(?:[.,]\d+)?\s*%|'
    r'\btop\s*\d+\b|'
    r'\b\d{1,2}(?:[eè]re|[eè]me|er|re|e|st|nd|rd|th|º|ª|°)\b|'
    r'\b\d+\s+(?:derni|premi|meilleur|last\b|first\b|best\b|'
    r'[uú]ltim|primer|mejor|melhor|letzt|erst|beste|laatst|eerst)\w*|'
    r'\b\d+\s+(?:num[eé]ros?|numbers?|n[uú]meros?|zahlen|nummers?|boules?|balls?|bolas?|kugeln?|ballen|'
    r'[eé]toiles?|stars?|estrellas?|estrelas?|sterne?|sterren|'
    r'grilles?|grids?|grelhas?|tirages?|draws?|sorteos?|sorteios?|ziehungen|trekkingen|'
    r'fois|times|veces|vezes|mal|keer|'
    r'ans?|years?|a[nñ]os|anos|jahren?|jaar|mois|months?|meses|monaten?|maanden?|'
    r'semaines?|weeks?|semanas|wochen|weken|paires?|pairs?|triplets?)\b',
    re.IGNORECASE
)

_COMBO_CHANCE_KW = (
    r'(?:chance|compl[eé]mentaire|bonus|sp[eé]cial|lucky(?:\s+number)?|'
    r'suerte|sorte|gl[üu]ckszahl|geluksnummer)'
)
_COMBO_STAR_KW = (
    r'(?:[eé]toiles?|lucky\s+stars?|stars?|estrellas?|estrelas?|sterne?|sterren|ster)'
)
_COMBO_CONJ = r'\s*(?:,|&|\+|-|et|and|y|e|und|en)\s*'

# game → (max boule, max secondaire, nb max de secondaires, mot-clé secondaire)
_COMBO_GAME_SPECS = {
    "loto": (49, 10, 1, _COMBO_CHANCE_KW),
    "em": (50, 12, 2, _COMBO_STAR_KW),
}


def _detect_combo_count(message: str) -> bool:
    """Detecte « combien de fois … » (6 langues) — paire si 2 numéros cités."""
    return bool(_COMBO_COUNT_RE.search(message))


def _detect_combo_with_secondary(message: str, game: str = "loto") -> bool:
    """Detecte « le 22 avec le chance 10 » / « le 22 avec l'étoile 3 » (6 langues, Q2).

    Connecteur (avec|with|con|com|mit|met) + mot chance/étoile + numéro. Le numéro
    principal exigé est vérifié au routage (au moins 2 numéros extraits).
    """
    kw = _COMBO_GAME_SPECS[game][3]
    return bool(re.search(
        r'\b(?:avec|with|con|com|mit|met)\b[^\d?!.]{0,30}?\b' + kw + r'\s*[:=]?\s*\d{1,2}\b',
        message, re.IGNORECASE,
    ))


def _is_combo_question(message: str) -> bool:
    """Lot Gemini 1 G8 — question de combinaison (paire, triplet, « combien de fois »).

    La phase P garde la priorité : « le 10, 12, 29, 34, 46 et 8 ensemble ? » n'est pas une grille.
    """
    return _detect_paires(message) or _detect_triplets(message) or _detect_combo_count(message)


def _dedupe(nums: list[int]) -> list[int]:
    """Elimine les doublons en preservant l'ordre."""
    seen = set()
    unique = []
    for n in nums:
        if n not in seen:
            seen.add(n)
            unique.append(n)
    return unique


def _extract_combo_numbers(message: str, game: str = "loto") -> dict:
    """Extrait les numéros d'une combinaison demandée (dates et quantités exclues).

    Returns: dict(main=list[int], secondary=list[int], out_of_range=bool)
      main      : boules (ordre du message, sans doublon)
      secondary : numéro chance (Loto, 1 max) ou étoiles (EM, 2 max), si le mot est cité
      out_of_range : un numéro hors plage du jeu (0, > 49/50, chance > 10, étoile > 12)
    """
    max_main, max_sec, max_sec_count, kw = _COMBO_GAME_SPECS[game]
    text = _COMBO_NOISE_RE.sub(" ", _mask_dates(message.lower()))
    secondary = []

    # « le 10 en numéro chance », « 3 als Stern »
    before_kw = re.compile(
        r'\b(\d{1,2})\s+(?:en|as|como|als)\s+(?:(?:le|la|the|el|o|der|de)\s+)?'
        r'(?:(?:num[eé]ro|number|n[uú]mero|nummer)\s+)?' + kw + r'\b',
        re.IGNORECASE,
    )
    # « chance 10 », « les étoiles 3 et 7 », « numéro chance : 10 »
    after_kw = re.compile(
        r'\b' + kw + r'\s*(?:n[°o]\s*)?[:=]?\s*(\d{1,2})\b(?:' + _COMBO_CONJ + r'(\d{1,2})\b)?',
        re.IGNORECASE,
    )

    def _take_before(m: re.Match) -> str:
        secondary.append(int(m.group(1)))
        return " "

    def _take_after(m: re.Match) -> str:
        secondary.append(int(m.group(1)))
        if m.group(2) and max_sec_count > 1:
            secondary.append(int(m.group(2)))
            return " "
        # Loto : 1 seul numéro chance — le nombre suivant reste une boule
        return " " + (m.group(2) or "") + " "

    text = before_kw.sub(_take_before, text)
    text = after_kw.sub(_take_after, text)

    main = _dedupe([int(x) for x in re.findall(r'\b(\d{1,2})\b', text)])
    secondary = _dedupe(secondary)
    out_of_range = (
        any(not 1 <= n <= max_main for n in main)
        or any(not 1 <= n <= max_sec for n in secondary)
        or len(secondary) > max_sec_count
    )
    return {"main": main, "secondary": secondary, "out_of_range": out_of_range}


# ═══════════════════════════════════════════════════════
# Phase P+ — Détection co-occurrences N>3 (4+, 5+ numéros ensemble)
# Redirige vers paires/triplets avec réponse honnête
# ═══════════════════════════════════════════════════════

_COOCCURRENCE_HIGH_N_PATTERN = re.compile(
    # FR — "4/5/6/7 numéros ensemble", "4 numéros qui sortent ensemble", "quadruplet"
    r'(?:[4-9]|1[0-9])\s+num[eé]ros?\s+(?:ensemble|qui\s+sort)|'
    r'(?:[4-9]|1[0-9])\s+num[eé]ros?\s+.{0,30}ensemble|'
    r'(?:[4-9]|1[0-9])\s+boules?\s+(?:ensemble|qui\s+sort)|'
    r'(?:[4-9]|1[0-9])\s+boules?\s+.{0,30}ensemble|'
    r'quadruplet|quintuplet|'
    r'combinaison\s+de\s+(?:[4-9]|1[0-9])|'
    r'group(?:e|ement)\s+de\s+(?:[4-9]|1[0-9])|'
    # EN — "4/5 numbers together", "5 numbers that come together", "quadruplet"
    r'(?:[4-9]|1[0-9])\s+numbers?\s+(?:together|that\s+c(?:o|a)me)|'
    r'(?:[4-9]|1[0-9])\s+numbers?\s+.{0,30}together|'
    r'combination\s+of\s+(?:[4-9]|1[0-9])|'
    r'group\s+of\s+(?:[4-9]|1[0-9])|'
    # ES — "4/5 números juntos"
    r'(?:[4-9]|1[0-9])\s+n[uú]meros?\s+(?:juntos|.{0,30}juntos)|'
    r'combinaci[oó]n\s+de\s+(?:[4-9]|1[0-9])|'
    # PT — "4/5 números juntos"
    r'(?:[4-9]|1[0-9])\s+n[uú]meros?\s+(?:juntos|.{0,30}juntos)|'
    r'combina[çc][aã]o\s+de\s+(?:[4-9]|1[0-9])|'
    # DE — "4/5 Zahlen zusammen"
    r'(?:[4-9]|1[0-9])\s+zahlen\s+(?:zusammen|.{0,30}zusammen)|'
    r'kombination\s+von\s+(?:[4-9]|1[0-9])|'
    # NL — "4/5 nummers samen"
    r'(?:[4-9]|1[0-9])\s+nummers?\s+(?:samen|.{0,30}samen)|'
    r'combinatie\s+van\s+(?:[4-9]|1[0-9])',
    re.IGNORECASE
)


# Pattern de classement/ranking — exclut les faux positifs co-occurrence
_RANKING_EXCLUSION_PATTERN = re.compile(
    r'(?:top|meilleur|premier|classement|ranking|'
    r'plus\s+fr[eé]quent\w*|plus\s+sorti\w*|plus\s+souvent|'
    r'moins\s+fr[eé]quent\w*|moins\s+sorti\w*|'
    r'les?\s+plus\s+(?:sorti\w*|fr[eé]quent\w*)|les?\s+moins\s+(?:sorti\w*|fr[eé]quent\w*)|'
    r'most\s+(?:drawn|common|frequent\w*|often)|least\s+(?:drawn|common|frequent\w*)|'
    r'm[aá]s\s+(?:frecuent\w*|sorteado\w*|comun\w*)|menos\s+(?:frecuent\w*|sorteado\w*)|'
    r'mais\s+(?:frequent\w*|sorteado\w*|comun\w*)|menos\s+(?:frequent\w*|sorteado\w*)|'
    r'h[aä]ufigst\w*|seltenst\w*|meistgezogen|'
    r'meest\s+(?:getrokken|voorkomend\w*)|minst\s+(?:getrokken|voorkomend\w*)|'
    r'vaakst\s+(?:getrokken|voor))',
    re.IGNORECASE
)


# Mots explicites de co-occurrence (ensemble/together/quadruplet...)
_COOCCURRENCE_EXPLICIT_PATTERN = re.compile(
    r'\b(?:ensemble|together|juntos|zusammen|samen|'
    r'quadruplets?|quintuplets?|groupements?)\b',
    re.IGNORECASE
)


def _detect_cooccurrence_high_n(message: str) -> bool:
    """Detecte les demandes de co-occurrences N>3 (quadruplets, quintuplets, etc.).
    Exclut les demandes de classement/ranking (ex: 'top 5 numéros les plus fréquents')
    qui doivent être traitées par Phase 3, SAUF si le message contient un mot
    explicite de co-occurrence (ensemble/together/quadruplet...)."""
    if not _COOCCURRENCE_HIGH_N_PATTERN.search(message):
        return False
    # Si ranking keywords SANS mots explicites de co-occurrence → Phase 3
    if _RANKING_EXCLUSION_PATTERN.search(message) and not _COOCCURRENCE_EXPLICIT_PATTERN.search(message):
        return False
    return True


# Réponses honnêtes "pas encore implémenté" — redirige vers paires/triplets
_COOCCURRENCE_HIGH_N_RESPONSES = {
    "fr": [
        "📊 Je n'ai pas encore l'analyse des combinaisons de {n} numéros, mais je peux te montrer les **paires** (2 numéros) ou les **triplets** (3 numéros) les plus fréquents ! Tu veux voir ?",
        "🔢 Les co-occurrences de {n} numéros ne sont pas disponibles pour le moment. Par contre, j'ai les **paires** et les **triplets** les plus fréquents dans la base — ça t'intéresse ?",
    ],
    "en": [
        "📊 I don't have {n}-number combination analysis yet, but I can show you the most frequent **pairs** (2 numbers) or **triplets** (3 numbers)! Want to see?",
        "🔢 Co-occurrences of {n} numbers aren't available yet. However, I do have the most frequent **pairs** and **triplets** from the database — interested?",
    ],
    "es": [
        "📊 Aún no tengo el análisis de combinaciones de {n} números, pero puedo mostrarte los **pares** (2 números) o **tripletes** (3 números) más frecuentes. ¿Te interesa?",
        "🔢 Las co-ocurrencias de {n} números no están disponibles de momento. Pero tengo los **pares** y **tripletes** más frecuentes en la base de datos. ¿Quieres ver?",
    ],
    "pt": [
        "📊 Ainda não tenho a análise de combinações de {n} números, mas posso mostrar-te os **pares** (2 números) ou **tripletos** (3 números) mais frequentes! Queres ver?",
        "🔢 As co-ocorrências de {n} números ainda não estão disponíveis. Mas tenho os **pares** e **tripletos** mais frequentes na base de dados — interessa-te?",
    ],
    "de": [
        "📊 Die Analyse von {n}-Zahlen-Kombinationen habe ich noch nicht, aber ich kann dir die häufigsten **Paare** (2 Zahlen) oder **Drillinge** (3 Zahlen) zeigen! Interesse?",
        "🔢 Co-Vorkommen von {n} Zahlen sind derzeit nicht verfügbar. Aber ich habe die häufigsten **Paare** und **Drillinge** in der Datenbank — interessiert?",
    ],
    "nl": [
        "📊 Ik heb nog geen analyse van combinaties van {n} nummers, maar ik kan je de meest voorkomende **paren** (2 nummers) of **drietallen** (3 nummers) tonen! Interesse?",
        "🔢 Co-voorkomens van {n} nummers zijn momenteel niet beschikbaar. Maar ik heb de meest voorkomende **paren** en **drietallen** in de database — interesse?",
    ],
}


def _get_cooccurrence_high_n_response(message: str, lang: str = "fr") -> str:
    """Retourne une reponse honnete pour les co-occurrences N>3."""
    # Extraire N du message
    m = re.search(r'(\d+)\s+(?:num[eé]ros?|numbers?|n[uú]meros?|zahlen|nummers?|boules?)', message, re.IGNORECASE)
    n = int(m.group(1)) if m else 5
    pool = _COOCCURRENCE_HIGH_N_RESPONSES.get(lang, _COOCCURRENCE_HIGH_N_RESPONSES["fr"])
    return random.choice(pool).format(n=n)
