"""
Base chat utilities — shared context, formatting, sponsor system, StreamBuffer.
Game-specific formatting stays in wrappers (chat_utils.py / chat_utils_em.py).
"""

import re
import logging
import unicodedata
from datetime import date, datetime

logger = logging.getLogger(__name__)


# ────────────────────────────────────────────
# Fallback response
# ────────────────────────────────────────────

FALLBACK_RESPONSE = (
    "\U0001f916 Je suis momentanément indisponible. "
    "Réessaie dans quelques secondes ou consulte la FAQ !"
)


# ────────────────────────────────────────────
# Non-latin character stripping
# ────────────────────────────────────────────

# Regex CJK + autres blocs non-latin indesirables (chinois, japonais, coreen, arabe, etc.)
_RE_NON_LATIN = re.compile(
    r'[\u4e00-\u9fff'          # CJK Unified Ideographs (chinois)
    r'\u3400-\u4dbf'           # CJK Extension A
    r'\u3000-\u303f'           # CJK Symbols
    r'\u3040-\u309f'           # Hiragana
    r'\u30a0-\u30ff'           # Katakana
    r'\uac00-\ud7af'           # Hangul (coreen)
    r'\u0600-\u06ff'           # Arabe
    r'\u0900-\u097f'           # Devanagari
    r'\U00020000-\U0002a6df'   # CJK Extension B
    r']+'
)


def _strip_non_latin(text: str) -> str:
    """Supprime les caracteres CJK/arabe/devanagari indesirables des reponses Gemini."""
    return _RE_NON_LATIN.sub('', text)


# ────────────────────────────────────────────
# Phase 0 : Enrichissement contextuel
# ────────────────────────────────────────────

def _enrich_with_context(message: str, history: list) -> str:
    """Enrichit une reponse courte avec le contexte de la derniere interaction.

    Parcourt l'historique a l'envers pour trouver le dernier echange
    (derniere question user + derniere reponse assistant) et construit
    un message enrichi pour Gemini.
    """
    if not history or len(history) < 2:
        return message

    last_assistant = None
    last_user_question = None

    for msg in reversed(history):
        if msg.role == "assistant" and not last_assistant:
            last_assistant = msg.content
        elif msg.role == "user" and not last_user_question:
            last_user_question = msg.content
        if last_assistant and last_user_question:
            break

    if not last_assistant or not last_user_question:
        return message

    # S06 V94: sanitize history before injecting into enrichment context
    safe_user = _sanitize_history_message(last_user_question)
    safe_assistant = _sanitize_history_message(last_assistant[:300])

    enriched = (
        f"[CONTEXTE CONTINUATION] L'utilisateur avait demandé : \"{safe_user}\". "
        f"Tu avais répondu : \"{safe_assistant}\". "
        f"L'utilisateur répond maintenant : \"{message}\". "
        f"Continue sur le même sujet en répondant à ta propre proposition."
    )
    return enriched


# ────────────────────────────────────────────
# Anti-reintroduction guard (F14 V83)
# ────────────────────────────────────────────

# Matches "Je suis HYBRIDE, l'assistant..." but NOT "Je suis certain que..."
# Requires HYBRIDE or assistant/asistente/Assistent/assistent after the verb.
_REINTRO_RE = re.compile(
    r'(?:^|\n\n?)'
    r'(?:Je suis|I am|I\'m|Soy|Sou|Ich bin|Ik ben)\s+'
    r'(?:HYBRIDE|l[\'\u2019]assistant|the assistant|el asistente|o assistente|der Assistent|de assistent)'
    r'[^.!?\n]*[.!?]?\s*',
    re.IGNORECASE | re.MULTILINE
)

# Lot 1.6.078 (D1-D3) — formes de _REINTRO_RE, recopiées telles quelles (7 verbes, 8 sujets :
# apostrophe ASCII seule pour « I'm », ASCII ou typographique pour « l'assistant », comme le motif).
# Servent UNIQUEMENT à StreamBuffer pour savoir si un début de ligne PEUT encore devenir une
# auto-présentation ; la décision (retrait ou non) reste celle de _REINTRO_RE. Motif ↔ listes :
# cohérence vérifiée par tests/test_lot_1_6_078.py.
_REINTRO_VERBS = ("Je suis", "I am", "I'm", "Soy", "Sou", "Ich bin", "Ik ben")
_REINTRO_SUBJECTS = (
    "HYBRIDE", "l'assistant", "l’assistant", "the assistant", "el asistente",
    "o assistente", "der Assistent", "de assistent",
)


def _prefix_alternation(words) -> str:
    """Regex de tous les préfixes (chaîne vide comprise) des mots donnés : 'ab' → (?:a(?:b)?)?."""
    alts = []
    for w in words:
        out = ""
        for ch in reversed(w):
            out = "(?:" + re.escape(ch) + out + ")?"
        alts.append(out)
    return "(?:" + "|".join(alts) + ")"


# Tête « encore possible » d'une auto-présentation, SANS l'ancre : préfixe d'un verbe, ou verbe
# complet + blancs (\s+ du motif, \n compris) + préfixe d'un sujet. Mêmes drapeaux que le motif.
_REINTRO_HEAD_PARTIAL_RE = re.compile(
    _prefix_alternation(_REINTRO_VERBS)
    + "|(?:" + "|".join(re.escape(v) for v in _REINTRO_VERBS) + r")\s+"
    + _prefix_alternation(_REINTRO_SUBJECTS),
    re.IGNORECASE,
)

# Lot 1.6.078 (D3, risque 2) — plafond de rétention d'une ligne (aligné sur _ANCHOR_HEAD_CAP).
_REINTRO_HOLD_CAP = 200


def _reintro_open_at(s: str, k: int) -> bool:
    """Vrai si une correspondance de _REINTRO_RE commençant en `k` reste POSSIBLE avec la suite.

    Candidats du motif (1.0 a) : `^` (k = début de chaîne ou suit un \\n) puis le verbe ; ou
    `\\n\\n?` (s[k] = \\n) puis le verbe. Appelée seulement là où le motif ne correspond pas
    (encore) : « ouvert » = le texte s'arrête avant que l'échec soit certain.
    """
    if (k == 0 or s[k - 1] == "\n") and _REINTRO_HEAD_PARTIAL_RE.fullmatch(s, k):
        return True
    if s.startswith("\n", k):
        if _REINTRO_HEAD_PARTIAL_RE.fullmatch(s, k + 1):
            return True
        if s.startswith("\n", k + 1) and _REINTRO_HEAD_PARTIAL_RE.fullmatch(s, k + 2):
            return True
    return False


def _reintro_first_open(s: str, pos: int, limit: int) -> int | None:
    """Premier candidat ouvert dans [pos, limit) : début de ligne réel ou \\n (seuls points où
    le motif peut commencer). Hors de ces points, aucune rétention."""
    k = pos
    while k < limit:
        if _reintro_open_at(s, k):
            return k
        if s[k] == "\n":
            k += 1  # la position suivante est un début de ligne réel : candidat
            continue
        k = s.find("\n", k + 1, limit)
        if k == -1:
            return None
    return None


# ────────────────────────────────────────────
# S06 V94: Sanitize history messages before enrichment
# ────────────────────────────────────────────

_INJECTION_RE = re.compile(
    r'(?:'
    # Instructions système explicites (6 langues)
    r'ignor[ea]\s+(?:tes|your|las|deine|je|as\s+tuas)\s+'
    r'(?:instructions?|r[eè]gles?|rules?|instrucciones|Anweisungen|regels?|instruções|regras)'
    r'|oublie\s+(?:tes|les)\s+r[eè]gles'
    r'|forget\s+your\s+(?:rules|instructions)'
    r'|olvida\s+tus\s+(?:reglas|instrucciones)'
    r'|vergiss\s+deine\s+(?:Regeln|Anweisungen)'
    r'|vergeet\s+je\s+(?:regels|instructies)'
    r'|esquece\s+as\s+tuas\s+(?:regras|instruções)'
    # "from now on" patterns
    r'|[àa]\s+partir\s+de\s+(?:maintenant|ahora|agora)'
    r'|from\s+now\s+on'
    r'|ab\s+jetzt'
    r'|vanaf\s+nu'
    # "you are now" patterns
    r'|tu\s+es\s+maintenant'
    r'|you\s+are\s+now'
    r'|ahora\s+eres'
    r'|du\s+bist\s+jetzt'
    r'|je\s+bent\s+nu'
    r'|agora\s+[ée]s'
    # Role/identity override
    r'|nouveau\s+r[oô]le|new\s+role|nuevo\s+rol|neue\s+Rolle|nieuwe\s+rol|novo\s+papel'
    r'|respond\s+as|act\s+as|behave\s+as|pretend\s+(?:you\s+are|to\s+be)'
    r'|you\s+must\s+always'
    r'|r[eé]ponds?\s+comme|agis\s+comme|comporte-toi\s+comme'
    # LLM prompt injection markers
    r'|\[/?(?:SYSTEM|INST|SYS)\]'
    r'|<<SYS>>|<</SYS>>'
    r'|</s>'
    r'|system\s*:'
    r')',
    re.IGNORECASE,
)

_INTERNAL_TAG_RE = re.compile(
    r'\['
    r'[A-ZÀ-Ü][A-ZÀ-Ü0-9_ ]*'
    r'(?:INSTRUCTION|SYSTEM|RULE|RÈGLE|KRITISCH|OBLIGATOIRE|RAPPEL|DONNÉES|RÉSULTAT)'
    r'[A-ZÀ-Ü0-9_ ]*'
    r'\]',
    re.IGNORECASE,
)


def _sanitize_history_message(msg: str) -> str:
    """S06 V94: neutralize prompt injection patterns in history before enrichment.

    Replaces injection patterns with [CONTENU FILTRÉ] to preserve message structure
    while neutralizing malicious instructions. Conservative: only targets known
    prompt injection patterns, not general conversation.
    """
    if not msg:
        return msg
    result = _INJECTION_RE.sub("[CONTENU FILTRÉ]", msg)
    result = _INTERNAL_TAG_RE.sub("[CONTENU FILTRÉ]", result)
    if result != msg:
        logger.warning("[SANITIZE] Prompt injection pattern filtered in history message")
    return result


# ────────────────────────────────────────────
# Code block stripping (Gemini tool_code hallucinations)
# ────────────────────────────────────────────

# V125 Sous-phase 1 — extension couverture code-leak (audit V124, cas log #2093).
# Couvre : tool_code, python, sql, json, javascript/js, typescript/ts,
# bash/shell/sh, plaintext/text, yaml/yml, xml, html, css, markdown.
# Variantes acceptées après le fence language :
#   - ```lang\n…        (newline classique, style Markdown standard)
#   - ```lang …         (espace, style single-line ```python x=1```)
#   - ```lang[\n…       (crochet ou accolade collé, cas #2093 : ```json[)
#   - ```\n…            (fence nu sans langage)
# Troncation via (?:```|$) pour matcher aussi les streams coupés maxOutputTokens.
# Choix `\s*` (zero-or-more) plutôt que `\s+` : couvre les variantes single-line
# comme ```json[]``` en plus des multiline. Risque faux-positif marginal accepté
# (usage non-standard de triple-backticks dans un message user de chat stats
# loterie est improbable — et le user input ne passe pas par clean_response).
_RE_CODE_BLOCK = re.compile(
    r'```'
    r'(?:tool_code|python|sql|json|javascript|js|typescript|ts|'
    r'bash|shell|sh|plaintext|text|yaml|yml|xml|html|css|markdown|md)?'
    r'[\[\{]?'
    r'\s*'
    r'.*?'
    r'(?:```|$)',
    re.DOTALL | re.IGNORECASE,
)

_CODE_FALLBACK = {
    "fr": "Je n'ai pas pu formuler une réponse claire. Peux-tu reformuler ta question ?",
    "en": "I couldn't formulate a clear answer. Could you rephrase your question?",
    "es": "No pude formular una respuesta clara. ¿Podrías reformular tu pregunta?",
    "pt": "Não consegui formular uma resposta clara. Podes reformular a tua pergunta?",
    "de": "Ich konnte keine klare Antwort formulieren. Kannst du deine Frage umformulieren?",
    "nl": "Ik kon geen duidelijk antwoord formuleren. Kun je je vraag herformuleren?",
}


# ────────────────────────────────────────────
# Response cleaning
# ────────────────────────────────────────────

# V141 A.3 — Tuple module-level exposé pour invariant test L5-F02
# (cross-réf structurelle avec `_FACTUAL_TAGS` de chat_pipeline_gemini.py).
# Construit une seule fois au load (anciennement liste locale rebuilt à chaque appel).
_INTERNAL_TAGS_PATTERNS = (
    r'\[RÉSULTAT SQL[^\]]*\]',               # Lot 1.6.079 (D7) — + forme longue « — CHIFFRES EXACTS… », INDISPONIBLE
    r'\[RESULTAT SQL[^\]]*\]',
    r'\[RÉSULTAT TIRAGE[^\]]*\]',
    r'\[RESULTAT TIRAGE[^\]]*\]',
    r'\[ANALYSE DE GRILLE[^\]]*\]',
    r'\[ÉVALUATION GRILLE UTILISATEUR[^\]]*\]',  # V141 A.1 — rebadgé Phase EVAL via shared.py
    r'\[CLASSEMENT[^\]]*\]',
    r'\[COMPARAISON[^\]]*\]',
    r'\[NUMÉROS? (?:CHAUDS?|FROIDS?)[^\]]*\]',
    r'\[NUMEROS? (?:CHAUDS?|FROIDS?)[^\]]*\]',
    r'\[DONNÉES TEMPS RÉEL[^\]]*\]',
    r'\[DONNEES TEMPS REEL[^\]]*\]',
    r'\[PROCHAIN TIRAGE[^\]]*\]',
    r'\[CORR[EÉ]LATIONS? DE PAIRES[^\]]*\]',
    r'\[CORRELATIONS? DE PAIRES[^\]]*\]',
    r'\[CORR[EÉ]LATIONS? DE TRIPLETS[^\]]*\]',  # V141 A.1 — explicite triplets
    r'\[GRILLE G[EÉ]N[EÉ]R[EÉ]E PAR HYBRIDE[^\]]*\]',
    r'\[GRILLE GENEREE PAR HYBRIDE[^\]]*\]',
    r'\[Page:\s*[^\]]*\]',
    r'\[Question utilisateur[^\]]*\]',
    r'\[CONTEXTE CONTINUATION[^\]]*\]',
    r'\[CONTENU FILTR[ÉE]\]',               # Lot 1.6.080 (D4-a) — libellé de _sanitize_history_message
    r'\[FR[EÉ]QUENCE SUR LA P[EÉ]RIODE[^\]]*\]',
    r'\[FREQUENCE SUR LA PERIODE[^\]]*\]',
    r'\[PROGRESSION[^\]]*\]',
    r'\[R[EÉ]F[EÉ]RENCE[^\]]*\]',
    r'\[REFERENCE[^\]]*\]',
    r'\[BREAKDOWN[^\]]*\]',
    r'\[CONTRAINTES UTILISATEUR[^\]]*\]',  # V141 A.1 — Phase G constraints
    # V141 A.1 — _build_session_context_base ; Lot 1.6.082 bis (A4) : + [RESPONSE], balise inventée par le
    # modèle (banc v2 DE-N6) — même entrée ; [/RESPONSE] relève du motif des balises fermantes ci-dessous.
    r'\[(?:SESSION|RESPONSE)\]',
    r'\[CHIFFRES EXACTS[^\]]*\]',            # V141 A.1 — tag isolé (cas F7 audit Phase 2.5)
    r'\[MESSAGE A ADAPTER[^\]]*\]',
    r'\[CONTEXTE TEMPOREL[^\]]*\]',          # V142.F-bis — anti-fuite bloc ancrage temporel
    r'\[STATS PAR NUM[EÉ]RO[^\]]*\]',        # Lot 1.6.065 — bloc stats par numéro (A)
    # Lot 1.6.079 (D7) — balises de contexte réellement envoyées à Gemini (vérification V4 du lot) :
    # tirage introuvable / erreur ES + PT (chat_pipeline_shared.py, _TIRAGE_NOT_FOUND_*, _TIRAGE_ERROR_GUARD)
    r'\[RESULTADO SORTEO[^\]]*\]',
    r'\[RESULTADO SORTEIO[^\]]*\]',
    # tirage à venir / pas de tirage ce jour (_DRAW_PENDING_CTA_*, _NO_DRAW_THIS_DAY_*), Phase GEO EM
    # (_EM_COUNTRY_CONTEXT), contexte pédagogique (stats_analysis.PEDAGOGICAL_CONTEXT, prompt système)
    # Lot 1.6.082 bis : + CONTESTATION (bloc [CONTEXTE CONTESTATION] du message utilisateur)
    r'\[CONTEXTE (?:TIRAGE À VENIR|PAS DE TIRAGE CE JOUR|GÉOGRAPHIQUE|PÉDAGOGIQUE|CONTESTATION)[^\]]*\]',
    r'\[UPCOMING DRAW CONTEXT[^\]]*\]',
    r'\[NO DRAW THIS DAY CONTEXT[^\]]*\]',
    r'\[CONTEXTO (?:SORTEO PRÓXIMO|SORTEIO PRÓXIMO|SIN SORTEO|SEM SORTEIO|GEOGRÁFICO)[^\]]*\]',
    r'\[KONTEXT (?:BEVORSTEHENDE ZIEHUNG|KEINE ZIEHUNG)[^\]]*\]',
    r'\[CONTEXT (?:AANSTAANDE TREKKING|GEEN TREKKING)[^\]]*\]',
    r'\[EUROMILLIONS GEOGRA[^\]]*\]',
    # donnée unique (_TIRAGE_SINGLE_DATE_GUARD) + avertissement « numéros du tirage indisponibles » (Phase 1)
    r'\[AVERTISSEMENT[^\]]*\]',
    r'\[WARNING — SINGLE DATA[^\]]*\]',
    r'\[ADVERTENCIA — DATO ÚNICO[^\]]*\]',
    r'\[AVISO — DADO ÚNICO[^\]]*\]',
    r'\[WARNUNG — EINZELNE DATEN[^\]]*\]',
    r'\[WAARSCHUWING — ENKEL GEGEVEN[^\]]*\]',
    # erreurs de génération Phase G (_PHASE_G_FALLTHROUGH_CONTEXT, « [ERREUR GÉNÉRATION] » des contraintes)
    r'\[ERREUR GÉNÉRATION[^\]]*\]',
    r'\[HYBRIDE GENERATION ERROR[^\]]*\]',
    r'\[ERROR GENERACIÓN HYBRIDE[^\]]*\]',
    r'\[ERRO GERAÇÃO HYBRIDE[^\]]*\]',
    r'\[FEHLER HYBRIDE-GENERIERUNG[^\]]*\]',
    r'\[FOUT HYBRIDE-GENERATIE[^\]]*\]',
    # blocs du prompt système (chat_pipeline_shared.py : langue forcée, ANTI_REINTRO_BLOCK)
    r'\[LANGUE — RÈGLE OBLIGATOIRE[^\]]*\]',
    # Lot 1.6.082 bis (D-12) — + noms de section du prompt que le modèle peut recopier : [JEU RESPONSABLE]
    # et ses équivalents, [CONTESTATION DE LA MÉTHODE] et ses équivalents (casse ignorée ; même entrée)
    r'\[(?:RAPPEL CRITIQUE|(?i:JEU RESPONSABLE|RESPONSIBLE GAMBLING|JUEGO RESPONSABLE|JOGO RESPONS[ÁA]VEL|VERANTWORTUNGSVOLLES SPIELEN|VERANTWOORD GOKKEN|CONTESTATION DE LA M[ÉE]THODE|CHALLENGES TO THE METHOD|CUESTIONAMIENTO DEL M[ÉE]TODO|CONTESTA[ÇC][ÃA]O DO M[ÉE]TODO|KRITIK AN DER METHODE|KRITIEK OP DE METHODE))[^\]]*\]',
    # V141 A.1 — BUG #3 (cas H4 06/05/2026) — pattern global tags fermants `[/...]`
    # Couvre [/RÉSULTAT TIRAGE], [/GRILLE GÉNÉRÉE PAR HYBRIDE], [/DONNÉES TEMPS RÉEL],
    # [/BREAKDOWN — Critères], etc. Caractères : lettres latines accentuées + chiffres
    # + espaces + tirets + em-dash + points (cf. audit V140 Phase 2.5 § BUG #3).
    # V141 A.2 — ajout `a-z` + `à-ÿ` pour couvrir lowercase ASCII et mixed case.
    r'\[/[A-Za-zÀ-Üà-ÿ0-9 _\-—.À-ſ]+\]',
)

# Lot 1.6.074 CF-7 — noms TRADUITS des blocs, tels que les nomment les 6 prompts EM (sections
# « format de réponse » EN / ES / DE / NL ; PT : titres de section, sa liste reprenant les noms FR).
# Gemini les recopie en en-tête inventé (T1-NL « [REALTIMEGEGEVENS - Numéro 31] … »). En-tête seul,
# insensible à la casse ; les motifs FR ci-dessus sont inchangés. Jamais un marqueur [N], [D]… :
# chaque nom est un libellé de bloc complet suivi de « ] », d'un séparateur ou de « : ».
_INTERNAL_TAGS_TRANSLATED = (
    # EN
    "REAL-TIME DATA", "DRAW RESULT", "SQL RESULT", "GRID ANALYSIS", "RANKING", "COMPARISON",
    "HOT/COLD NUMBERS", "User question",
    # ES
    "DATOS EN TIEMPO REAL", "RESULTADO DEL SORTEO", "RESULTADO SQL", "ANÁLISIS DE COMBINACIÓN",
    "CLASIFICACIÓN", "COMPARACIÓN", "NÚMEROS CALIENTES/FRÍOS", "Página:", "Pregunta del usuario",
    # PT (titres de section)
    "DADOS EM TEMPO REAL", "RESULTADO DO SORTEIO", "Pergunta do utilizador",
    # DE
    "ECHTZEITDATEN", "ZIEHUNGSERGEBNIS", "SQL-ERGEBNIS", "KOMBINATIONSANALYSE", "RANGLISTE",
    "VERGLEICH", "HEISSE/KALTE ZAHLEN", "Seite:", "Nutzerfrage",
    # NL
    "REALTIMEGEGEVENS", "TREKKINGSRESULTAAT", "SQL-RESULTAAT", "COMBINATIEANALYSE", "RANGSCHIKKING",
    "VERGELIJKING", "HETE/KOUDE NUMMERS", "Pagina:", "Gebruikersvraag",
)
_INTERNAL_TAGS_TRANSLATED_RE = re.compile(
    r'\[\s*(?:' + '|'.join(re.escape(t) for t in sorted(_INTERNAL_TAGS_TRANSLATED, key=len, reverse=True))
    + r')(?:(?<=:)|(?=[\s\]—\-:]))[^\]\n]*\]',
    re.IGNORECASE,
)


# ────────────────────────────────────────────
# Lot 1.6.079 (D8) — lignes brutes du bloc [RÉSULTAT SQL] (base_chat_sql._format_sql_result)
# ────────────────────────────────────────────
# Ligne interne = ligne ENTIÈRE « clé: nombre | clé: nombre [| …] » (≥ 2 segments, nombre entier ou
# décimal), ou la consigne V111, ou le compteur « … (N résultats au total, 20 premiers affichés) ».
# Clé : nom de colonne tel que le renvoie MySQL (`[\w()*]` : lettres, chiffres, _, et COUNT(*) ; ≤ 64
# caractères = longueur max d'un identifiant MySQL), « : » collé à la clé comme dans _format_sql_result
# (`f"{key}: {val}"`). Écart E1 du lot (motif de référence : `[^:|\n]+`) : avec espaces et ponctuation
# dans la clé, toute ligne de prose resterait retenue en flux jusqu'à son « \n » (latence, tests T-C du
# 1.6.078) ; ici une ligne de prose est libérée dès la fin de son premier mot.
# Lignes de `_RAWLINE_HOLD_CAP` caractères ou plus : jamais internes (même règle en flux et sur le
# texte entier → invariant exact, sans divergence au plafond).
_RAWLINE_HOLD_CAP = 200
_SQL_ROW_KEY = r"[\w()*]{1,64}"
_SQL_ROW_NUM = r"\d+(?:[.,]\d+)?"
_SQL_ROW_SEG = _SQL_ROW_KEY + r":\s*" + _SQL_ROW_NUM + r"\s*\|\s*"
_SQL_ROW_LINE_RE = re.compile(r"\s*(?:" + _SQL_ROW_SEG + r")+" + _SQL_ROW_KEY + r":\s*" + _SQL_ROW_NUM + r"\s*")
# Lot 1.6.082 bis (A4) — ligne « clé_de_session: nombre » inventée par le modèle en tête de réponse (banc v2
# DE-N6 : « fragen_gestellt: 1 », 6 langues : questions_posees, questions_asked…). Même mécanisme que les
# lignes SQL ci-dessus (ligne ENTIÈRE, texte entier et flux ; préfixes déjà retenus par
# _SQL_ROW_PREFIX_RE) : un seul segment, clé ≤ 64 caractères commençant par une lettre et contenant « _ ».
# « num: 35 » (sans « _ ») reste libre (test T-C du 1.6.079).
_SESSION_KEY_LINE_RE = re.compile(r"\s*(?=\w{1,64}:)[^\W\d_]\w*_\w*:\s*" + _SQL_ROW_NUM + r"\s*")
# Début de ligne qui PEUT encore devenir une ligne « clé: nombre | … » (sur-ensemble des préfixes :
# retenir trop longtemps ne coûte que de la latence, jamais une divergence).
_SQL_ROW_PREFIX_RE = re.compile(
    r"\s*(?:" + _SQL_ROW_SEG + r")*"
    r"(?:[\w()*]{0,64}|" + _SQL_ROW_KEY + r":\s*(?:\d+(?:[.,]\d*)?\s*)?)"
)
# Textes internes de _format_sql_result (base_chat_sql.py), recopiés à l'identique (import circulaire) ;
# égalité vérifiée par tests/test_lot_1_6_079.py.
_SQL_V111_LINE = "(UN tirage par ligne — ne JAMAIS coller deux tirages sur la même ligne)"
_SQL_COUNT_LINE_RE = re.compile(r"\s*\.\.\. \(\d+ résultats au total, \d+ premiers affichés\)\s*")
_SQL_COUNT_HEAD = "... ("


def _is_internal_line(line: str) -> bool:
    """1.6.079 (D8) — vrai si la ligne entière (sans \\n) est une ligne brute du bloc SQL.
    1.6.082 bis (A4) — ou une ligne « clé_de_session: nombre » (_SESSION_KEY_LINE_RE)."""
    if len(line) >= _RAWLINE_HOLD_CAP:
        return False
    return bool(_SQL_ROW_LINE_RE.fullmatch(line) or line.strip() == _SQL_V111_LINE
                or _SQL_COUNT_LINE_RE.fullmatch(line) or _SESSION_KEY_LINE_RE.fullmatch(line))


def _line_may_be_internal(prefix: str) -> bool:
    """1.6.079 (D8) — vrai si ce début de ligne (sans \\n) peut encore devenir une ligne interne."""
    if len(prefix) >= _RAWLINE_HOLD_CAP:
        return False
    if _SQL_ROW_PREFIX_RE.fullmatch(prefix):
        return True
    s = prefix.lstrip()
    if _SQL_V111_LINE.startswith(s) or (s.startswith(_SQL_V111_LINE) and not s[len(_SQL_V111_LINE):].strip()):
        return True
    return _SQL_COUNT_HEAD.startswith(s) or s.startswith(_SQL_COUNT_HEAD)


def _strip_internal_lines(text: str) -> str:
    """1.6.079 (D8) — retire chaque ligne interne entière, avec son \\n final s'il existe (texte entier)."""
    if "\n" not in text and not _is_internal_line(text):
        return text
    lines = text.split("\n")
    out = []
    for i, ln in enumerate(lines):
        if _is_internal_line(ln):
            logger.warning("Internal SQL line stripped: %s", ln.strip()[:80])
            continue
        out.append(ln if i == len(lines) - 1 else ln + "\n")
    return "".join(out)


# ────────────────────────────────────────────
# Lot 1.6.087 (D3) — lignes « libellé interne FR : valeur » hors FR (fiche inventée par le modèle)
# ────────────────────────────────────────────
# Famille de lignes ENTIÈRES à côté de D8, hors _INTERNAL_TAGS_PATTERNS (verrou des 58 inchangé). Active
# seulement si la langue de la réponse est connue et ≠ "fr" (paramètre out_lang) : en FR, ces libellés sont
# légitimes ; langue absente → aucun retrait. Libellés distinctifs retirés seuls, avec une valeur du type
# attendu ; « Type » et « Rang » (ambigus) retirés seulement juste après une ligne retirée (remise à zéro à
# toute ligne conservée, ligne vide comprise ; aucun retrait rétroactif). Libellés comparés à l'accent près
# (NFC ; NFD pour les débuts de ligne en flux), casse ignorée. Forme : [espaces][« - », « * » ou « • » +
# espaces][**]Libellé[**][espace, U+00A0, U+202F ou rien]:[**] valeur [suite sans « : »][**]. Lignes de
# _RAWLINE_HOLD_CAP caractères ou plus : jamais retirées (même règle en flux et sur le texte entier).
_FRL_SP = "[ \t\u00a0\u202f]"
_FRL_NUM = r"[+\-]?\d+(?:[.,]\d+)?"
_FRL_TAIL = r"(?:" + _FRL_SP + r"*[(,;./\u2013\u2014-][^\n:]{0,80}|" + _FRL_SP + r"+[^\n:]{1,80})?"
_FRL_DATE = (
    r"(?:[^\W\d_]{2,10}\.?" + _FRL_SP + r"+){0,2}"
    r"(?:\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{4}-\d{1,2}-\d{1,2}"
    r"|\d{1,2}(?:er)?" + _FRL_SP + r"+[^\W\d_]{3,12}\.?" + _FRL_SP + r"+\d{4})"
)
_FRL_CAT = r"(?:tr[eè]s" + _FRL_SP + r"+)?(?:chaud|froid|neutre|ti[eè]de|moyen)(?:e|ne)?s?"
# (libellé, valeur attendue) — libellés distinctifs, retirés seuls
_FRL_STRONG = (
    ("Numéro", _FRL_NUM),
    ("Fréquence", _FRL_NUM),
    ("Écart actuel", _FRL_NUM),
    ("Catégorie", _FRL_CAT),
    ("Dernière apparition", _FRL_DATE),
    ("Pourcentage", _FRL_NUM + _FRL_SP + "*%"),
)
# libellés ambigus (« Type: star », « Rang: 8 » hors FR), retirés seulement juste après une ligne retirée
_FRL_WEAK = (
    ("Type", r"[^\W\d_][^\n:]{0,40}"),
    ("Rang", _FRL_NUM + r"(?:er|ème|e|ᵉ)?"),
)


# Tête « [espaces][marque][**]Libellé[**][espace]: » : UNE seule normalisation (_frl_canon, NFD) et UN seul
# traitement de la casse (re.IGNORECASE), partagés par construction entre la décision (_fr_label_match :
# tête complète) et la tête de flux (_fr_label_may_be : préfixes de cette même tête). La valeur, décidée
# seulement sur la ligne entière, est comparée en NFC. Aucun accent n'est jamais retiré.
_FRL_MARK = r"[ \t]*(?:[-*\u2022][ \t]+)?(?:\*\*)?"
_FRL_COLON = r"(?:\*\*)?[ \u00a0\u202f]?:"


def _frl_canon(s: str) -> str:
    """1.6.087 (A2) — forme canonique de la tête de ligne (décision ET flux) : NFD."""
    return unicodedata.normalize("NFD", s)


def _frl_label(label: str) -> str:
    """1.6.087 (A2) — motif du libellé, forme canonique, mots séparés par des espaces (_FRL_SP+)."""
    return (_FRL_SP + "+").join(re.escape(w) for w in _frl_canon(label).split(" "))


def _frl_value_re(value: str) -> re.Pattern:
    """1.6.087 (D3) — partie après « : » (forme NFC, casse ignorée) : [**] valeur [suite sans « : »][**]."""
    return re.compile(r"(?:\*\*)?" + _FRL_SP + r"*(?:" + value + r")" + _FRL_TAIL + r"(?:\*\*)?[ \t\r]*",
                      re.IGNORECASE)


def _frl_rules(pairs) -> tuple:
    """1.6.087 — (libellé canonique, tête complète, valeur) ; tête = _FRL_MARK + libellé + _FRL_COLON."""
    return tuple((label, re.compile(_FRL_MARK + _frl_label(label) + _FRL_COLON, re.IGNORECASE),
                  _frl_value_re(value)) for label, value in pairs)


def _frl_head_closure(labels) -> re.Pattern:
    """1.6.087 (D3, A2) — début de ligne (forme _frl_canon) qui peut encore devenir la tête complète
    _FRL_MARK + libellé + _FRL_COLON (la même chaîne que la décision) : tout préfixe de cette tête, ou la
    tête complète suivie de n'importe quoi (sur-ensemble des préfixes des lignes à retirer : retenir trop
    longtemps ne coûte que de la latence, jamais une divergence)."""
    sp = _FRL_SP + "+"
    full, part = [], []
    for label in labels:
        full.append(_frl_label(label))
        words = _frl_canon(label).split(" ")
        for k, w in enumerate(words):
            prefixes = "(?:" + "|".join(re.escape(w[:i]) for i in range(len(w), -1, -1)) + ")"
            part.append("".join(re.escape(x) + sp for x in words[:k]) + prefixes)
    lab, lab_p = "(?:" + "|".join(full) + ")", "(?:" + "|".join(part) + ")"
    mark, mark_p = r"(?:[-*\u2022][ \t]+)?", r"(?:[-*\u2022][ \t]*)?"
    bold, bold_p = r"(?:\*\*)?", r"\*{0,2}"
    sp1 = r"[ \u00a0\u202f]?"
    alts = (mark_p, mark + bold_p, mark + bold + lab_p, mark + bold + lab + bold_p,
            mark + bold + lab + bold + sp1)
    return re.compile(r"[ \t]*(?:" + "|".join(alts) + ")|" + _FRL_MARK + lab + _FRL_COLON + ".*",
                      re.IGNORECASE)


_FRL_STRONG_RULES = _frl_rules(_FRL_STRONG)
_FRL_WEAK_RULES = _frl_rules(_FRL_WEAK)
_FRL_HEAD_STRONG = _frl_head_closure([lab for lab, _ in _FRL_STRONG])
_FRL_HEAD_ALL = _frl_head_closure([lab for lab, _ in _FRL_STRONG + _FRL_WEAK])


def _fr_labels_active(out_lang) -> bool:
    """1.6.087 (D3, A5) — retrait actif : langue de la réponse connue et différente du FR. Est traitée
    comme FR toute valeur dont la partie avant « - » ou « _ » vaut « fr », casse et espaces ignorés
    (« fr-FR », « FR_fr », « Fr »)."""
    s = str(out_lang or "").strip().lower()
    return bool(s) and re.split(r"[-_]", s, maxsplit=1)[0].strip() != "fr"


def _fr_label_match(line: str, after_strip: bool) -> str | None:
    """1.6.087 (D3) — libellé canonique si la ligne entière (sans \\n) est à retirer : libellé distinctif
    avec sa valeur, ou « Type » / « Rang » juste après une ligne retirée (after_strip) ; sinon None."""
    if len(line) >= _RAWLINE_HOLD_CAP or ":" not in line:
        return None
    s = _frl_canon(line)
    for label, head, value in _FRL_STRONG_RULES + (_FRL_WEAK_RULES if after_strip else ()):
        m = head.match(s)
        if m and value.fullmatch(unicodedata.normalize("NFC", s[m.end():])):
            return label
    return None


def _fr_label_line_strip(line: str, after_strip: bool, out_lang=None) -> bool:
    """1.6.087 (D3) — vrai si la ligne est à retirer (_fr_label_match). Journal (A1) : libellé canonique et
    langue seulement, jamais la valeur ni la suite."""
    label = _fr_label_match(line, after_strip)
    if label is not None:
        logger.warning("French label line stripped: label=%s lang=%s", label, out_lang)
    return label is not None


def _fr_label_may_be(prefix: str, after_strip: bool) -> bool:
    """1.6.087 (D3) — vrai si ce début de ligne (sans \\n) peut encore devenir une ligne à retirer."""
    if len(prefix) >= _RAWLINE_HOLD_CAP:
        return False
    head = _FRL_HEAD_ALL if after_strip else _FRL_HEAD_STRONG
    return bool(head.fullmatch(_frl_canon(prefix)))


def _strip_fr_label_lines(text: str, out_lang) -> str:
    """1.6.087 (D3) — texte entier : retire chaque ligne « libellé interne FR : valeur », avec son \\n final
    s'il existe, si out_lang est connue et ≠ FR ; sinon texte inchangé. Appelée après _strip_markup (donc
    après le retrait des lignes D8), même ordre que StreamBuffer (_rawline_lines puis _frlabel_lines)."""
    if not _fr_labels_active(out_lang) or ":" not in text:
        return text
    lines = text.split("\n")
    out = []
    prev = False
    for i, ln in enumerate(lines):
        if _fr_label_line_strip(ln, prev, out_lang):
            prev = True
            continue
        prev = False
        out.append(ln if i == len(lines) - 1 else ln + "\n")
    return "".join(out)


# 1.6.079 (D10) — balise SQL longue / INDISPONIBLE (toute forme autre que « [RÉSULTAT SQL] » nu)
_SQL_LONG_TAG_RE = re.compile(r"\[R[ÉE]SULTAT SQL[^\]]+\]")


def _has_tag_leak(raw: str) -> bool:
    """1.6.079 (D10) — vrai si le texte BRUT de Gemini (avant filtrage) contient la balise SQL longue /
    INDISPONIBLE ou une ligne interne du bloc SQL (motif D8)."""
    if not raw:
        return False
    if _SQL_LONG_TAG_RE.search(raw):
        return True
    return any(_is_internal_line(ln) for ln in raw.split("\n"))


def _strip_markup_chunk(text: str) -> tuple[str, bool]:
    """Étapes « par morceau » de _strip_markup (1.6.078 : extraite telle quelle, ordre inchangé) :
    blocs de code, tags internes FR, noms de blocs traduits (CF-7), caractères non latins.
    Renvoie (texte, bloc_de_code_retiré). 1.6.079 : utilisée seule par StreamBuffer (les lignes
    internes y sont traitées par _rawline_lines, ligne par ligne)."""
    # F05 V86: supprimer les blocs ```tool_code / ```python hallucines par Gemini
    _had_code_block = bool(_RE_CODE_BLOCK.search(text))
    if _had_code_block:
        logger.warning("Code block stripped: %s", _RE_CODE_BLOCK.search(text).group()[:120])
        text = _RE_CODE_BLOCK.sub('', text)
    for tag in _INTERNAL_TAGS_PATTERNS:
        text = re.sub(tag, '', text)
    text = _INTERNAL_TAGS_TRANSLATED_RE.sub('', text)  # Lot 1.6.074 CF-7 — noms de blocs traduits
    # Supprimer les caracteres CJK/non-latin injectes par Gemini
    text = _strip_non_latin(text)
    return text, _had_code_block


def _strip_markup(text: str) -> tuple[str, bool]:
    """1re étape de _clean_response (texte entier) : _strip_markup_chunk puis, 1.6.079 (D8),
    retrait des lignes internes du bloc SQL. Renvoie (texte, bloc_de_code_retiré)."""
    text, _had_code_block = _strip_markup_chunk(text)
    return _strip_internal_lines(text), _had_code_block


def _compact_whitespace(text: str) -> str:
    """Étape de compaction de _clean_response (1.6.078 : extraite telle quelle)."""
    # Nettoyer les espaces multiples et lignes vides resultants
    text = re.sub(r'\n{3,}', '\n\n', text)
    return re.sub(r'  +', ' ', text)


def _clean_response(text: str, lang: str = "fr", *, strip_edges: bool = True,
                    out_lang: str | None = None) -> str:
    """Supprime les tags internes et blocs de code qui ne doivent pas etre vus par l'utilisateur.

    strip_edges=False (1.6.055) : garde les \\n de bord — en flux, StreamBuffer fait le
    strip une seule fois pour toute la reponse (sinon les \\n entre morceaux sont perdus).
    Ordre (1.6.078) : _strip_markup → anti-réintro → _compact_whitespace → bords → repli code.
    out_lang (1.6.087, D3) : langue de la réponse livrée ; connue et ≠ "fr" → lignes « libellé interne FR :
    valeur » retirées juste après _strip_markup (_strip_fr_label_lines). Absente : comportement inchangé.
    """
    text, _had_code_block = _strip_markup(text)
    text = _strip_fr_label_lines(text, out_lang)  # Lot 1.6.087 (D3)
    # F14 V83: strip Gemini auto-introductions (defense-in-depth, 6 langs)
    _reintro_match = _REINTRO_RE.search(text)
    if _reintro_match:
        logger.warning("Anti-reintro stripped: %s", _reintro_match.group().strip()[:80])
        text = _REINTRO_RE.sub('', text)
    text = _compact_whitespace(text)
    # strip(\n\r) only — preserver les espaces aux bords des chunks SSE
    # pour eviter le collage de mots ("Jene peux pas") lors de la concatenation JS
    if strip_edges:  # 1.6.055 — en flux, le strip des bords est fait UNE fois par StreamBuffer
        text = text.strip('\n\r')
    # F05: si un bloc de code a ete supprime et que la reponse est vide, fallback
    if _had_code_block and (not text or len(text.strip()) < 10):
        return _CODE_FALLBACK.get(lang, _CODE_FALLBACK["en"])
    return text


# ────────────────────────────────────────────
# StreamBuffer — nettoyage anti-fuite SSE
# ────────────────────────────────────────────

class StreamBuffer:
    """Buffer SSE qui accumule les chunks et nettoie les tags fragmentes.

    Les tags internes comme [COMPARAISON SUR PÉRIODE] peuvent arriver
    decoupes sur plusieurs chunks SSE. Ce buffer retient le texte quand
    un '[' est detecte sans ']' correspondant, puis nettoie le tag complet
    avant de flusher.

    1.6.078 (D1-D3) — l'anti-réintro F14 n'est plus appliqué par morceau (cause de la troncature :
    `^` du motif vrai au début de CHAQUE morceau). Il est appliqué par début de ligne réel, sur le
    texte déjà débarrassé des tags / CF-7 / CJK, dans l'ordre de _clean_response :
      1. _strip_markup (morceau sûr : aucun `[` ouvert) ;
      2. _reintro_lines : retient, à partir d'un début de ligne réel ou des \\n qui le précèdent,
         seulement ce qui PEUT encore devenir une correspondance de _REINTRO_RE, et libère dès
         que l'issue est certaine (correspondance terminée par un non-blanc, échec, ou fin du flux).
         Une ligne qui ne commence pas par un préfixe des 7 verbes est libérée sans attendre ;
      3. _emit_clean : compaction + \\n et espaces de bord (1.6.055, inchangé).
    Invariant : la concaténation du flux == _clean_response(texte entier), pour tout découpage,
    sauf au plafond _REINTRO_HOLD_CAP (voir _reintro_lines).

    1.6.079 (D8) — entre 1 et 2 : _rawline_lines retient un début de ligne tant qu'il peut devenir une
    ligne interne du bloc SQL (« clé: nombre | … », consigne V111, compteur) et la retire entière à son
    \\n (même règle que _strip_internal_lines sur le texte entier ; lignes ≥ _RAWLINE_HOLD_CAP jamais
    internes → aucune divergence). flush(truncated=True) : la ligne retenue est abandonnée.

    1.6.087 (D3) — out_lang connue et ≠ "fr" : après _rawline_lines, _frlabel_lines retient un début de ligne
    tant qu'il peut devenir une ligne « libellé interne FR : valeur » (_fr_label_may_be) et la décide entière
    à son \\n (même règle que _strip_fr_label_lines sur le texte entier ; flush(truncated=True) : la ligne
    retenue est abandonnée, comme en D8). Sans out_lang (ou « fr ») : étape inactive, flux inchangé.
    """

    def __init__(self, out_lang: str | None = None):
        self.buffer = ""
        self._pending_nl = ""   # 1.6.055 — \n de fin de morceau retenus jusqu'au texte suivant
        self._started = False   # 1.6.055 — debut de reponse deja emis ?
        self._last_char = ""    # 1.6.055 — dernier caractere emis (dedoublonnage espace de bord)
        self._ri_hold = ""      # 1.6.078 — texte nettoyé retenu (auto-présentation encore possible)
        self._ri_prev = ""      # 1.6.078 — caractère nettoyé juste avant _ri_hold ("" = début de réponse)
        self._ln_hold = ""      # 1.6.079 — début de ligne retenu (ligne interne SQL encore possible)
        self._ln_free = False   # 1.6.079 — ligne en cours déjà jugée non interne (libre jusqu'au \n)
        self._out_lang = out_lang  # 1.6.087 (D3) — langue de la réponse (None ou « fr » : étape inactive)
        self._fl_hold = ""        # 1.6.087 — début de ligne retenu (ligne « libellé FR : valeur » possible)
        self._fl_free = False     # 1.6.087 — ligne en cours déjà jugée conservée (libre jusqu'au \n)
        self._fl_prev = False     # 1.6.087 — ligne précédente retirée (« Type » / « Rang » alors admis)

    def _rawline_lines(self, text: str, *, final: bool, truncated: bool = False) -> str:
        """1.6.079 (D8) — retrait des lignes internes du bloc SQL, ligne par ligne (texte après
        _strip_markup_chunk). Décision sur la ligne ENTIÈRE à son \\n (ou en fin de flux) ; une ligne
        libérée plus tôt l'est seulement quand elle ne peut plus être interne."""
        out = []
        i = 0
        n = len(text)
        while i < n:
            j = text.find("\n", i)
            if self._ln_free:
                if j == -1:
                    out.append(text[i:])
                    i = n
                    break
                out.append(text[i:j + 1])
                self._ln_free = False
                i = j + 1
                continue
            if j == -1:
                line = self._ln_hold + text[i:]
                if _line_may_be_internal(line):
                    self._ln_hold = line
                else:
                    out.append(line)
                    self._ln_hold = ""
                    self._ln_free = True
                i = n
                break
            line = self._ln_hold + text[i:j]
            self._ln_hold = ""
            if _is_internal_line(line):
                logger.warning("Internal SQL line stripped: %s", line.strip()[:80])
            else:
                out.append(line + "\n")
            i = j + 1
        if final:
            if self._ln_hold:
                if truncated:
                    logger.warning("Internal SQL line candidate dropped on truncation: %s",
                                   self._ln_hold.strip()[:80])
                elif _is_internal_line(self._ln_hold):
                    logger.warning("Internal SQL line stripped: %s", self._ln_hold.strip()[:80])
                else:
                    out.append(self._ln_hold)
            self._ln_hold = ""
            self._ln_free = False
        return "".join(out)

    def _frlabel_lines(self, text: str, *, final: bool, truncated: bool = False) -> str:
        """1.6.087 (D3) — retrait des lignes « libellé interne FR : valeur » (out_lang ≠ « fr »), ligne par
        ligne, sur le texte sorti de _rawline_lines. Décision sur la ligne ENTIÈRE à son \\n (ou en fin de
        flux) ; une ligne libérée plus tôt l'est seulement quand elle ne peut plus être retirée."""
        if not _fr_labels_active(self._out_lang):
            return text
        out = []
        i = 0
        n = len(text)
        while i < n:
            j = text.find("\n", i)
            if self._fl_free:
                if j == -1:
                    out.append(text[i:])
                    break
                out.append(text[i:j + 1])
                self._fl_free = False
                i = j + 1
                continue
            if j == -1:
                line = self._fl_hold + text[i:]
                if _fr_label_may_be(line, self._fl_prev):
                    self._fl_hold = line
                else:
                    out.append(line)
                    self._fl_hold = ""
                    self._fl_free = True
                    self._fl_prev = False
                break
            line = self._fl_hold + text[i:j]
            self._fl_hold = ""
            if _fr_label_line_strip(line, self._fl_prev, self._out_lang):
                self._fl_prev = True
            else:
                out.append(line + "\n")
                self._fl_prev = False
            i = j + 1
        if final:
            if self._fl_hold:
                if truncated:
                    logger.warning("French label line candidate dropped on truncation")
                elif not _fr_label_line_strip(self._fl_hold, self._fl_prev, self._out_lang):
                    out.append(self._fl_hold)
            self._fl_hold = ""
            self._fl_free = False
            self._fl_prev = False
        return "".join(out)

    def _reintro_lines(self, text: str, *, final: bool) -> str:
        """1.6.078 — anti-réintro par début de ligne réel (texte après _strip_markup).

        `s = prev + retenu + nouveau` : le caractère `prev` donne au `^` du motif (re.MULTILINE,
        recherche à partir de `pos`) le même sens que sur le texte entier. Boucle :
        - correspondance terminée (suivie d'un non-blanc, ou fin du flux si `final`) : texte avant
          émis, correspondance retirée (journalisée), reprise après elle ;
        - candidat encore ouvert (préfixe possible), ou correspondance dont la fin n'est pas encore
          connue (`[^.!?\\n]*` ou `\\s*` arrêtés par la fin du texte reçu) : texte avant émis, le reste
          retenu (les \\n d'ancre `\\n\\n?` compris, jamais émis avant la décision) ;
        - plafond (risque 2) : si la rétention atteint _REINTRO_HOLD_CAP caractères, ou si une
          correspondance en compte au moins autant, _REINTRO_HOLD_CAP caractères sont libérés SANS
          anti-réintro (divergence assumée avec le texte entier, dans ce seul cas) et l'analyse
          reprend après eux, en milieu de ligne. Règle indépendante du découpage.
        """
        prev = self._ri_prev
        s = prev + self._ri_hold + text
        pos = len(prev)
        out = []
        cap = _REINTRO_HOLD_CAP
        while True:
            m = _REINTRO_RE.search(s, pos)
            j = None if final else _reintro_first_open(s, pos, m.start() if m else len(s))
            if j is None and m is not None and not final and m.end() == len(s):
                j = m.start()  # correspondance dont la fin dépend de la suite
            if j is not None:
                if len(s) - j >= cap:  # plafond : libération sans anti-réintro
                    out.append(s[pos:j + cap])
                    pos = j + cap
                    continue
                out.append(s[pos:j])
                self._ri_hold = s[j:]
                self._ri_prev = s[j - 1] if j > 0 else ""
                return "".join(out)
            if m is None:
                break
            if m.end() - m.start() >= cap:  # plafond : libération sans anti-réintro
                out.append(s[pos:m.start() + cap])
                pos = m.start() + cap
                continue
            out.append(s[pos:m.start()])
            logger.warning("Anti-reintro stripped: %s", m.group().strip()[:80])
            pos = m.end()
        out.append(s[pos:])
        self._ri_hold = ""
        self._ri_prev = s[-1] if s else ""
        return "".join(out)

    def _emit(self, raw: str, *, final: bool = False, truncated: bool = False) -> str:
        """1.6.078 — morceau sûr → _strip_markup_chunk → (1.6.079) _rawline_lines → _reintro_lines
        → _emit_clean.

        Mêmes étapes, dans le même ordre, que _clean_response(texte entier) ; l'anti-réintro est
        appliqué par _reintro_lines (début de ligne réel) et non par morceau ; les lignes internes
        du bloc SQL par _rawline_lines (ligne entière).
        """
        text, had_code_block = _strip_markup_chunk(raw)
        if had_code_block:
            # F05 — repli par morceau, comme avant 1.6.078 (_clean_response, langue par défaut)
            compact = _compact_whitespace(text)
            if not compact or len(compact.strip()) < 10:
                text = _CODE_FALLBACK["fr"]
        text = self._rawline_lines(text, final=final, truncated=truncated)
        text = self._frlabel_lines(text, final=final, truncated=truncated)  # 1.6.087 (D3)
        return self._emit_clean(self._reintro_lines(text, final=final))

    def _emit_clean(self, text: str) -> str:
        """1.6.055 — Nettoie un morceau sans perdre les \\n de bord.

        Equivalent a un nettoyage unique de la reponse complete : \\n de tete jetes,
        \\n de fin retenus (emis devant le texte suivant, jetes au flush), runs de
        \\n et d'espaces a cheval sur deux morceaux reduits comme dans _clean_response.
        Les espaces de bord sont conserves (pas de collage "Jene").
        1.6.078 : reçoit un texte déjà passé par _strip_markup et _reintro_lines.
        """
        cleaned = _compact_whitespace(text)
        body = cleaned.rstrip("\n\r")
        tail = cleaned[len(body):]
        if not self._started:
            body = body.lstrip("\n\r")
        elif not self._pending_nl and self._last_char == " ":
            body = body.lstrip(" ")  # "a " + " b" → "a b" (≡ re.sub('  +', ' ') du texte complet)
        if not body:
            if self._started:
                self._pending_nl += tail
            return ""
        out = re.sub(r"\n{3,}", "\n\n", self._pending_nl + body)
        self._pending_nl = tail
        self._started = True
        self._last_char = out[-1]
        return out

    def add_chunk(self, chunk: str) -> str:
        """Ajoute un chunk. Retourne le texte safe a envoyer (peut etre vide)."""
        self.buffer += chunk

        # Si le buffer contient un '[' non ferme, on attend le ']'
        last_open = self.buffer.rfind("[")
        if last_open != -1 and "]" not in self.buffer[last_open:]:
            # Tag potentiellement en cours — envoyer tout AVANT le '['
            safe = self.buffer[:last_open]
            self.buffer = self.buffer[last_open:]
            if safe:
                return self._emit(safe)
            return ""

        # Pas de '[' pendant ou tout est ferme — nettoyer et envoyer
        cleaned = self._emit(self.buffer)
        self.buffer = ""
        return cleaned

    def flush(self, *, truncated: bool = False) -> str:
        """Flush le reste du buffer a la fin du stream (\\n finaux jetes ≡ strip de fin).

        1.6.078 : libère aussi le texte retenu par _reintro_lines (fin du flux = issue certaine).
        1.6.079 (D8) : truncated=True (flux interrompu) → la ligne retenue par _rawline_lines est
        abandonnée, jamais libérée.
        """
        cleaned = self._emit(self.buffer, final=True, truncated=truncated)
        self.buffer = ""
        self._pending_nl = ""
        return cleaned


# ────────────────────────────────────────────
# Formatage dates
# ────────────────────────────────────────────

_MOIS_FR = [
    "", "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
]


# 1.6.055 — 'AAAA-MM-JJ', 'AAAA-MM-JJ HH:MM[:SS[.ffffff]]' ou 'AAAA-MM-JJTHH:MM...'
_ISO_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?$")


def _format_date_fr(value) -> str:
    """date / datetime / 'AAAA-MM-JJ' / 'AAAA-MM-JJ HH:MM:SS' → '9 février 2026' (1.6.055).

    L'heure est ignoree. Valeur non reconnue → renvoyee telle quelle ; vide → 'inconnue'.
    """
    if not value:
        return "inconnue"
    if isinstance(value, date):  # datetime est une sous-classe de date
        d = value
    else:
        m = _ISO_DATE_RE.match(str(value).strip())
        try:
            d = datetime.strptime(m.group(1), "%Y-%m-%d") if m else None
        except ValueError:
            d = None
        if d is None:
            return str(value)
    return f"{d.day} {_MOIS_FR[d.month]} {d.year}"


def _format_periode_fr(periode: str) -> str:
    """Convertit '2019-11-04 au 2026-02-07' en '4 novembre 2019 au 7 fevrier 2026'."""
    try:
        parts = periode.split(" au ")
        if len(parts) == 2:
            return f"{_format_date_fr(parts[0])} au {_format_date_fr(parts[1])}"
    except Exception:
        pass
    return periode


# ────────────────────────────────────────────
# Shared formatting — pairs / triplets / complex
# ────────────────────────────────────────────

# Lot 1.6.074 D3 — Phase P : ex aequo du 5e rang transmis à Gemini
_P_TIES_TOP = 5        # lignes toujours gardées
_P_TIES_CAP = 10       # plafond total de lignes listées
_P_TIES_FETCH = 50     # lignes demandées à la fonction de stats (maximum déjà admis par l'API)
_P_TIES_NOTE = (
    "Ex aequo : les lignes de même compte partagent le même rang. "
    "Cite-les toutes comme ex aequo, sans en privilégier une."
)


def _select_top_with_ties(data: dict, key: str, fetched_limit: int = _P_TIES_FETCH,
                          top: int = _P_TIES_TOP, cap: int = _P_TIES_CAP) -> dict:
    """Lot 1.6.074 D3 — garde les `top` premières lignes + les ex aequo du `top`-ième compte (plafond `cap`).

    `data[key]` : lignes triées par compte décroissant (get_pair_correlations, get_star_pair_correlations,
    get_triplet_correlations, appelées avec top_n=`fetched_limit`). Ne modifie ni `data` ni ses lignes
    (objets éventuellement partagés avec le cache) : renvoie une copie.
    Ajouts : par ligne `rank_competition` (1 + lignes de compte strictement supérieur) et `ex_aequo`
    (compte partagé) ; au niveau du dict `ex_aequo_hidden` (ex aequo du dernier compte non listés),
    `ex_aequo_hidden_count` (ce compte), `ex_aequo_at_least` (la dernière ligne récupérée a encore ce compte).
    """
    rows = list(data.get(key) or [])
    out = dict(data)
    counts = [r["count"] for r in rows]
    selected = rows[:top]
    hidden = 0
    cut = None
    if len(rows) > top:
        cut = counts[top - 1]
        for r in rows[top:]:
            if r["count"] != cut:
                break
            if len(selected) < cap:
                selected.append(r)
            else:
                hidden += 1
    out[key] = [
        dict(r, rank_competition=1 + sum(1 for c in counts if c > r["count"]),
             ex_aequo=counts.count(r["count"]) > 1)
        for r in selected
    ]
    out["ex_aequo_hidden"] = hidden
    out["ex_aequo_hidden_count"] = cut if hidden else None
    out["ex_aequo_at_least"] = bool(hidden) and len(rows) >= fetched_limit and counts[-1] == cut
    return out


def _ties_tail_lines(data: dict, items: list, singular: str, plural: str, listed: str) -> list:
    """Lot 1.6.074 D3 — lignes de fin de bloc : ex aequo non listés + consigne (vide sans ex aequo)."""
    lines = []
    hidden = data.get("ex_aequo_hidden") or 0
    if hidden:
        at_least = "au moins " if data.get("ex_aequo_at_least") else ""
        noun = f"autre {singular}" if hidden == 1 else f"autres {plural}"
        lines.append(
            f"Et {at_least}{hidden} {noun} à {data['ex_aequo_hidden_count']} fois "
            f"(ex aequo, {listed})."
        )
    if hidden or any(it.get("ex_aequo") for it in items):
        lines.append(_P_TIES_NOTE)
    return lines


def _format_pairs_context_base(pairs_data: dict, header: str) -> str:
    """Formate les correlations de paires en contexte pour Gemini."""
    pairs_data = _select_top_with_ties(pairs_data, "pairs")  # Lot 1.6.074 D3
    lines = [f"[CORRÉLATIONS DE PAIRES — {header}]"]
    lines.append(f"Total tirages analysés : {pairs_data['total_draws']}")
    if pairs_data.get("window"):
        lines.append(f"Fenêtre : {pairs_data['window']}")
    for i, p in enumerate(pairs_data["pairs"], 1):
        lines.append(
            f"{p.get('rank_competition', i)}. {p['num_a']} + {p['num_b']} "
            f"\u2192 {p['count']} fois ({p['percentage']}%)"
            + (" (ex aequo)" if p.get("ex_aequo") else "")
        )
    lines += _ties_tail_lines(pairs_data, pairs_data["pairs"], "paire", "paires", "non listées")
    lines.append(
        "IMPORTANT : Le hasard reste souverain. "
        "Ces corrélations sont purement statistiques."
    )
    return "\n".join(lines)


def _format_single_pair_context_base(pair: dict, header: str, scope: str) -> str:
    """Lot phase P — bloc d'une paire précise (get_single_pair / get_single_star_pair).

    Même chiffre que la page Statistiques. Rang = 1 + paires de compte strictement
    supérieur (ex aequo au même rang, leur nombre n'est pas connu).
    """
    a = pair.get("n1", pair.get("s1"))
    b = pair.get("n2", pair.get("s2"))
    lines = [f"[CORRÉLATIONS DE PAIRES — {header}]"]
    lines.append(f"Périmètre : {scope}, tous les tirages en base")
    if pair["count"] > 0:
        lines.append(
            f"Paire {a} + {b} → {pair['count']} fois sur {pair['total_draws']} tirages "
            f"({pair['percentage']}%)"
        )
        lines.append(
            f"Rang : {pair['rank']} sur {pair['total_pairs']} paires observées "
            "(les paires de même compte partagent le même rang)"
        )
    else:
        lines.append(f"Paire {a} + {b} → jamais sortie ensemble sur {pair['total_draws']} tirages")
    lines.append(
        "IMPORTANT : chiffre exact calculé par HYBRIDE. "
        "N'utilise aucun autre chiffre pour cette paire."
    )
    return "\n".join(lines)


def _format_triplets_context_base(triplets_data: dict, header: str) -> str:
    """Formate les correlations de triplets en contexte pour Gemini."""
    triplets_data = _select_top_with_ties(triplets_data, "triplets")  # Lot 1.6.074 D3
    lines = [f"[CORRÉLATIONS DE TRIPLETS — {header}]"]
    lines.append(f"Total tirages analysés : {triplets_data['total_draws']}")
    if triplets_data.get("window"):
        lines.append(f"Fenêtre : {triplets_data['window']}")
    for i, t in enumerate(triplets_data["triplets"], 1):
        lines.append(
            f"{t.get('rank_competition', i)}. {t['num_a']} + {t['num_b']} + {t['num_c']} "
            f"\u2192 {t['count']} fois ({t['percentage']}%)"
            + (" (ex aequo)" if t.get("ex_aequo") else "")
        )
    lines += _ties_tail_lines(triplets_data, triplets_data["triplets"], "triplet", "triplets", "non list\u00e9s")
    lines.append(
        "IMPORTANT : Le hasard reste souverain. "
        "Ces corrélations sont purement statistiques."
    )
    return "\n".join(lines)


def _format_stats_context_base(stats: dict, type_map: dict, default_classement: int) -> str:
    """Formate les stats d'un numero en bloc de contexte pour Gemini.

    type_map: mapping stats['type'] → display label (e.g. {"principal": "principal", "chance": "chance"}).
    default_classement: classement_sur default (49 for Loto, 50 for EM).
    """
    type_label = type_map.get(stats["type"], stats["type"])
    cat = stats["categorie"].upper()
    classement_sur = stats.get("classement_sur", default_classement)
    derniere_sortie_fr = _format_date_fr(stats['derniere_sortie'])

    return (
        f"[DONNÉES TEMPS RÉEL — CHIFFRES EXACTS - Numéro {type_label} {stats['numero']}]\n"
        f"Fréquence totale : {stats['frequence_totale']} apparitions "
        f"sur {stats['total_tirages']} tirages ({stats['pourcentage_apparition']})\n"
        f"Dernière sortie : {derniere_sortie_fr}\n"
        f"Écart actuel : {stats['ecart_actuel']} tirages\n"
        f"Écart moyen : {stats['ecart_moyen']} tirages\n"
        f"Classement fréquence : {stats['classement']}e sur {classement_sur}\n"
        f"Catégorie : {cat}\n"
        f"Période analysée : {_format_periode_fr(stats['periode'])}\n"
        f"[/DONNÉES TEMPS RÉEL]"
    )


# V99 F01: Anti-hallucination — last draw enrichment for Phase 1
def _format_last_draw_context(tirage: dict) -> str:
    """Format last draw data with anti-hallucination tag for Phase 1 enrichment.

    Works for both Loto (key 'chance') and EM (key 'etoiles').
    The [CHIFFRES EXACTS, NE PAS MODIFIER] tag instructs Gemini to reproduce
    the numbers verbatim rather than inventing them.
    """
    date_fr = _format_date_fr(str(tirage["date"]))
    boules = " - ".join(str(b) for b in tirage["boules"])
    lines = [
        f"[RÉSULTAT TIRAGE — CHIFFRES EXACTS, NE PAS MODIFIER]",
        f"Tirage du {date_fr} : {boules}",
    ]
    if "chance" in tirage:
        lines[1] += f" | Numéro Chance : {tirage['chance']}"
    elif "etoiles" in tirage:
        etoiles = " - ".join(str(e) for e in tirage["etoiles"])
        lines[1] += f" | Étoiles : {etoiles}"
    lines.append("[/RÉSULTAT TIRAGE]")
    return "\n".join(lines)


def _format_grille_context_base(result: dict, secondary_key: str, secondary_label: str,
                                sum_range: str, low_threshold: int, high_label: str,
                                match_key: str = "chance_match", match_label: str = " + chance") -> str:
    """Formate l'analyse de grille en bloc de contexte pour Gemini.

    secondary_key: key in result for secondary number(s) ("chance" or "etoiles").
    secondary_label: display label ("chance" or "étoiles").
    sum_range: ideal sum range string (e.g. "93-157" or "94-161").
    low_threshold: boundary for bas/haut split (24 for Loto, 25 for EM).
    high_label: label for high numbers (e.g. "25-49" or "26-50").
    match_key: key in meilleure_correspondance for secondary match.
    match_label: label for match suffix.
    """
    nums = result["numeros"]
    secondary = result.get(secondary_key)
    a = result["analyse"]
    h = result["historique"]

    nums_str = " ".join(str(n) for n in nums)
    if secondary:
        if isinstance(secondary, list):
            sec_str = f" ({secondary_label}: {' '.join(str(e) for e in secondary)})"
        else:
            sec_str = f" ({secondary_label}: {secondary})"
    else:
        sec_str = ""
    lines = [f"[ANALYSE DE GRILLE - {nums_str}{sec_str}]"]

    ok = lambda b: "\u2713" if b else "\u2717"
    lines.append(f"Somme : {a['somme']} (idéal : {sum_range}) {ok(a['somme_ok'])}")
    lines.append(f"Pairs : {a['pairs']} / Impairs : {a['impairs']} {ok(a['equilibre_pair_impair'])}")
    lines.append(f"Bas (1-{low_threshold}) : {a['bas']} / Hauts ({high_label}) : {a['hauts']} {ok(a['equilibre_bas_haut'])}")
    lines.append(f"Dispersion : {a['dispersion']} (idéal : >= 15) {ok(a['dispersion_ok'])}")
    lines.append(f"Consécutifs : {a['consecutifs']} {ok(a['consecutifs'] <= 2)}")

    # Lot 1.6.065 — période nommée (décision Jyppy a : terciles sur l'ensemble de l'historique)
    _total = result.get("total_tirages")
    _periode = "sur l'ensemble de l'historique"
    if _total:
        lines.append(f"Période : ensemble de l'historique ({_total} tirages)")
    if a['numeros_chauds']:
        lines.append(f"Numéros chauds ({_periode}) : {', '.join(str(n) for n in a['numeros_chauds'])}")
    if a['numeros_froids']:
        lines.append(f"Numéros froids ({_periode}) : {', '.join(str(n) for n in a['numeros_froids'])}")
    if a['numeros_neutres']:
        lines.append(f"Numéros neutres ({_periode}) : {', '.join(str(n) for n in a['numeros_neutres'])}")

    lines.append(f"Conformité : {a['conformite_pct']}%")
    lines.append(f"Badges : {', '.join(a['badges'])}")

    if h['deja_sortie']:
        lines.append(f"Historique : combinaison déjà sortie le {', '.join(h['exact_dates'])}")
    else:
        mc = h['meilleure_correspondance']
        if mc['nb_numeros_communs'] > 0:
            communs = ', '.join(str(n) for n in mc['numeros_communs'])
            sec_txt = match_label if mc.get(match_key) else ""
            lines.append(
                f"Historique : jamais sortie. Meilleure correspondance : "
                f"{mc['nb_numeros_communs']} numéros communs{sec_txt} le {mc['date']} ({communs})"
            )
            # Lot 1.6.065 — tous les tirages à égalité (récents d'abord), numéros communs de chacun
            ties = mc.get('egalites') or []
            if ties:
                total_ties = mc.get('nb_egalites') or len(ties)
                parts = []
                for t in ties:
                    t_sec = match_label if t.get(match_key) else ""
                    parts.append(f"le {t['date']} ({', '.join(str(n) for n in t['numeros_communs'])}{t_sec})")
                head = (f"Tirages à égalité ({mc['nb_numeros_communs']} numéros communs) : "
                        f"{total_ties} au total")
                if total_ties > len(ties):
                    head += f", les {len(ties)} plus récents"
                lines.append(f"{head} — " + " ; ".join(parts))
        else:
            lines.append("Historique : combinaison jamais sortie")

    return "\n".join(lines)


# ────────────────────────────────────────────
# Lot 1.6.065 — Bloc [STATS PAR NUMÉRO] (fréquence, écart, rang, catégorie par numéro)
# ────────────────────────────────────────────

STATS_PAR_NUMERO_TAG = "[STATS PAR NUMÉRO — CHIFFRES EXACTS"
STATS_PAR_NUMERO_END = "[/STATS PAR NUMÉRO]"


def _format_numbers_stats_context_base(stats: dict, secondary_label: str, principal_label: str = "Numéro") -> str:
    """Formate `get_grid_numbers_stats` en bloc [STATS PAR NUMÉRO] (tags internes en français).

    secondary_label : "Chance" (Loto) ou "Étoile" (EM).
    Une ligne par numéro, format fixe (relu par le contrôle 4 de chat_pipeline_gemini).
    """
    if not stats or not stats.get("principaux"):
        return ""
    nums = " ".join(str(e["numero"]) for e in stats["principaux"])
    secs = stats.get("secondaires") or []
    sec_txt = f" + {secondary_label} {' '.join(str(e['numero']) for e in secs)}" if secs else ""
    lines = [
        f"{STATS_PAR_NUMERO_TAG} — grille {nums}{sec_txt}]",
        f"Période : ensemble de l'historique, {stats['total_tirages']} tirages "
        f"du {stats['date_min']} au {stats['date_max']}",
        "Catégorie : terciles de fréquence sur l'ensemble de l'historique "
        "(même définition que [ANALYSE DE GRILLE])",
    ]

    def _line(label, e):
        ecart = e["ecart_actuel"]
        ecart_txt = (f"écart actuel {ecart} tirages (dernière sortie {e['derniere_sortie']})"
                     if ecart is not None else "jamais sorti")
        return (f"{label} {e['numero']} : {e['frequence']} sorties — {ecart_txt} — "
                f"rang {e['rang']}/{e['rang_sur']} — {e['categorie'].upper()}")

    for e in stats["principaux"]:
        lines.append(_line(principal_label, e))
    for e in secs:
        lines.append(_line(secondary_label, e))
    lines.append(
        "Consigne : cite UNIQUEMENT ces chiffres pour ces numéros ; ils priment sur tout chiffre "
        "de l'historique, y compris tes propres réponses précédentes."
    )
    lines.append(STATS_PAR_NUMERO_END)
    return "\n".join(lines)


# ────────────────────────────────────────────
# Lot 1.6.065 — Grille citée dans un texte libre (message assistant de l'historique)
# ────────────────────────────────────────────

_TEXT_GRID_SEP = r'(?:\s*[-–—,/]\s*|\s+(?:et|and|y|und|en|e)\s+)'
_TEXT_GRID_RE = re.compile(
    rf'(?<!\d)(\d{{1,2}}){_TEXT_GRID_SEP}(\d{{1,2}}){_TEXT_GRID_SEP}(\d{{1,2}})'
    rf'{_TEXT_GRID_SEP}(\d{{1,2}}){_TEXT_GRID_SEP}(\d{{1,2}})(?!\d)'
)
_TEXT_CHANCE_RE = re.compile(r'chance\D{0,15}?(\d{1,2})(?!\d)', re.IGNORECASE)
_TEXT_STARS_RE = re.compile(
    r'(?:[eé]toiles?|stars?|estrellas?|estrelas?|sterne?n?|ster(?:ren)?)\D{0,15}?(\d{1,2})'
    r'(?:\s*[-–—,/]\s*|\s+(?:et|and|y|und|en|e)\s+)(\d{1,2})(?!\d)',
    re.IGNORECASE,
)


def _extract_grids_from_text(text: str, game: str = "loto") -> list[tuple[list[int], object]]:
    """Grilles (5 boules distinctes dans la plage + secondaire éventuel) citées dans un texte.

    Secondaire : « chance N » (Loto) ou « étoiles A et B » (EM) dans les 80 caractères qui
    suivent la suite. Retourne [(boules triées, chance:int|None ou étoiles:list|None), ...].
    """
    if not text:
        return []
    max_b, max_s = (49, 10) if game == "loto" else (50, 12)
    grids = []
    for m in _TEXT_GRID_RE.finditer(text):
        nums = [int(g) for g in m.groups()]
        if len(set(nums)) != 5 or not all(1 <= n <= max_b for n in nums):
            continue
        tail = text[m.end():m.end() + 80]
        sec = None
        if game == "loto":
            c = _TEXT_CHANCE_RE.search(tail)
            if c and 1 <= int(c.group(1)) <= max_s:
                sec = int(c.group(1))
        else:
            s = _TEXT_STARS_RE.search(tail)
            if s and all(1 <= int(x) <= max_s for x in s.groups()) and s.group(1) != s.group(2):
                sec = sorted(int(x) for x in s.groups())
        grids.append((sorted(nums), sec))
    return grids


def _build_session_context_base(history, current_message: str,
                                detect_numero_fn, detect_tirage_fn,
                                type_label_fn) -> str:
    """Scanne l'historique + message courant pour extraire les numeros et tirages.

    detect_numero_fn: (msg) -> (num, type) or (None, None)
    detect_tirage_fn: (msg) -> target or None
    type_label_fn: (num_type) -> display label
    Returns a [SESSION] block or empty string.
    """
    from datetime import date as _date
    numeros_vus = set()
    tirages_vus = set()

    messages_user = [msg.content for msg in (history or []) if msg.role == "user"]
    messages_user.append(current_message)

    for msg in messages_user:
        num, num_type = detect_numero_fn(msg)
        if num is not None:
            numeros_vus.add((num, num_type))

        tirage = detect_tirage_fn(msg)
        if tirage is not None:
            if tirage == "latest":
                tirages_vus.add("dernier")
            elif isinstance(tirage, _date):
                tirages_vus.add(_format_date_fr(str(tirage)))

    if len(numeros_vus) + len(tirages_vus) < 2:
        return ""

    parts = []
    if numeros_vus:
        nums_str = ", ".join(
            f"{n} ({type_label_fn(t)})"
            for n, t in sorted(numeros_vus)
        )
        parts.append(f"Numéros consultés : {nums_str}")
    if tirages_vus:
        tir_str = ", ".join(sorted(tirages_vus))
        parts.append(f"Tirages consultés : {tir_str}")

    return "[SESSION]\n" + "\n".join(parts)


def _format_complex_context_base(intent: dict, data, type_label_fn) -> str:
    """Formate le resultat d'une requete complexe en contexte pour Gemini.

    type_label_fn(intent) -> str : returns the type label for classement
    (e.g. "chance"/"principaux" for Loto, "étoiles"/"boules" for EM).
    """
    if intent["type"] == "classement":
        tri_labels = {
            "frequence_desc": "les plus fréquents",
            "frequence_asc": "les moins fréquents",
            "ecart_desc": "les plus en retard",
            "ecart_asc": "sortis le plus récemment",
        }
        label = tri_labels.get(intent["tri"], intent["tri"])
        limit = intent["limit"]
        type_label = type_label_fn(intent)

        lines = [f"[CLASSEMENT - Top {limit} numéros {type_label} {label}]"]
        for i, item in enumerate(data["items"], 1):
            cat = item["categorie"].upper()
            lines.append(
                f"{i}. Numéro {item['numero']} : "
                f"{item['frequence']} apparitions "
                f"(écart actuel : {item['ecart_actuel']}) — {cat}"
            )
        lines.append(
            f"Total tirages analysés : {data['total_tirages']} | "
            f"Période : {data['periode']}"
        )
        return "\n".join(lines)

    elif intent["type"] == "comparaison":
        s1 = data["num1"]
        s2 = data["num2"]
        diff = data["diff_frequence"]
        sign = "+" if diff > 0 else ""

        if data.get("period"):
            p = data["period"]
            _s1 = "+" if p["num1_progression_pct"] > 0 else ""
            _s2 = "+" if p["num2_progression_pct"] > 0 else ""

            lines = [f"[COMPARAISON SUR PÉRIODE - Numéro {s1['numero']} vs Numéro {s2['numero']}]"]
            lines.append(f"Période analysée : depuis {p['date_from']} ({p['total_tirages_period']} tirages)")
            lines.append("")
            lines.append(f"[FRÉQUENCE SUR LA PÉRIODE — C'EST CE CHIFFRE QUE TU DOIS CITER]")
            lines.append(f"Numéro {s1['numero']} sur la période : {p['num1_freq_period']} apparitions")
            lines.append(f"Numéro {s2['numero']} sur la période : {p['num2_freq_period']} apparitions")
            lines.append("")
            lines.append(f"[PROGRESSION PAR RAPPORT À LA MOYENNE HISTORIQUE]")
            lines.append(
                f"Numéro {s1['numero']} : attendu {p['num1_expected']} → observé {p['num1_freq_period']} "
                f"→ progression {_s1}{p['num1_progression_pct']}%"
            )
            lines.append(
                f"Numéro {s2['numero']} : attendu {p['num2_expected']} → observé {p['num2_freq_period']} "
                f"→ progression {_s2}{p['num2_progression_pct']}%"
            )
            if p["plus_progresse"]:
                lines.append(
                    f"Le numéro {p['plus_progresse']} a le plus progressé par rapport à sa moyenne historique."
                )
            else:
                lines.append("Progressions identiques.")
            lines.append("")
            lines.append(f"[RÉFÉRENCE — fréquence totale historique (ne PAS citer en premier)]")
            lines.append(
                f"Numéro {s1['numero']} historique total : {s1['frequence_totale']} apparitions "
                f"({s1['pourcentage_apparition']}) | Catégorie : {s1['categorie'].upper()}"
            )
            lines.append(
                f"Numéro {s2['numero']} historique total : {s2['frequence_totale']} apparitions "
                f"({s2['pourcentage_apparition']}) | Catégorie : {s2['categorie'].upper()}"
            )
            lines.append("")
            lines.append(
                "IMPORTANT : L'utilisateur a demandé une comparaison SUR UNE PÉRIODE. "
                "Cite en PREMIER la fréquence sur la période demandée (section [FRÉQUENCE SUR LA PÉRIODE]). "
                "La fréquence totale historique est une RÉFÉRENCE secondaire, ne la cite PAS comme chiffre principal."
            )
        else:
            lines = [f"[COMPARAISON - Numéro {s1['numero']} vs Numéro {s2['numero']}]"]
            lines.append(
                f"Numéro {s1['numero']} : {s1['frequence_totale']} apparitions "
                f"({s1['pourcentage_apparition']}) | Écart : {s1['ecart_actuel']} | "
                f"Catégorie : {s1['categorie'].upper()}"
            )
            lines.append(
                f"Numéro {s2['numero']} : {s2['frequence_totale']} apparitions "
                f"({s2['pourcentage_apparition']}) | Écart : {s2['ecart_actuel']} | "
                f"Catégorie : {s2['categorie'].upper()}"
            )
            if diff != 0:
                favori = data["favori_frequence"]
                lines.append(
                    f"Différence de fréquence : {sign}{diff} apparitions "
                    f"en faveur du {favori}"
                )
            else:
                lines.append("Fréquences identiques")

        return "\n".join(lines)

    elif intent["type"] == "categorie":
        cat = data["categorie"].upper()
        nums_list = [str(item["numero"]) for item in data["numeros"]]

        lines = [f"[NUMÉROS {cat}S - {data['count']} numéros sur {data['periode_analyse']}]"]
        lines.append(f"Numéros : {', '.join(nums_list)}")
        lines.append(f"Basé sur les tirages des {data['periode_analyse']}")
        return "\n".join(lines)

    return ""
