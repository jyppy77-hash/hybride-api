"""
Lot 1.6.082 bis (variante B) — contestation de la méthode détectée par le code.

Décisions Jyppy du 10/12/2026 (D-1 à D-9, audit `rapport_audit_detection_082bis.md`) :

detect_contestation(message, lang, history) -> None | "detresse" | "contestation" | "relance"
  Fonction pure (motifs, aucun effet de bord), appelée UNE fois par _prepare_chat_context_base, sur le
  message d'origine et l'historique brut envoyé par le client (schemas.ChatMessage ou dicts).
  1. Détresse d'abord : "detresse" → aucune injection (la règle [JEU RESPONSABLE] du prompt s'applique).
  2. Contestation : vocabulaire de méthode ET lexique de critique, dans la langue `lang`.
  3. Relance (« t'es sûr », « avoue »…) comptée si
     - le dernier message utilisateur de l'historique est une contestation ou une relance (condition
       principale), ou
     - ce dernier message contient un mot de méthode ET une contestation ou une relance figure parmi les
       2 derniers messages utilisateur (condition secondaire).
     Les messages utilisateur de l'historique sont classés par la même règle, sur une fenêtre bornée
     (_MAX_DEPTH derniers messages utilisateur) : même résultat qu'un appel récursif de profondeur bornée.
  Limite connue : une contestation écrite dans une autre langue que `lang` n'est pas détectée (D083-10 :
  la contestation garde la langue du module).

detect_detresse_any(message) -> bool  (lot 1.6.083, D083-3)
  Détresse cherchée dans l'UNION des 6 lexiques, sur le message normalisé (la langue du message peut
  différer de celle du module : le Loto envoie toujours « fr »). Fonction pure.

critique_covers(words, lang) -> bool  (lot 1.6.083, D083-4)
  Vrai si chaque mot d'insulte trouvé est aussi un mot de critique de la langue `lang`.

help_line(game, lang) / help_present(text, game, lang)  (lot 1.6.083, D083-7 (b))
  Ligne d'aide ajoutée par le code après la réponse du modèle en cas de détresse (EM : numéro ou site du
  pool L3 de la langue ; Loto : FR, Joueurs Info Service) ; dédoublonnage sur le numéro (chiffres seuls,
  espaces et points retirés) ou sur le site.

empathy_opening(text, final) -> None | (texte, ouverture_reconnue, retiree)  (lot 1.6.083, D083-11)
  Première phrase d'empathie (verbe de compréhension + frustration / déception / doute / question) retirée
  en tête de réponse quand le reste contient un des 3 faits du bloc ou plus de 20 caractères. Même fonction
  en flux (tampon de tête) et en non-flux ; None = décision impossible sur un début de texte (flux).

build_contest_block(game, lang) -> str
  Bloc [CONTEXTE CONTESTATION] ajouté au message utilisateur (jamais au contexte d'enrichissement).
  Loto : toujours le bloc FR, lien /methodologie (D-7). EM : bloc de la langue, lien EM_URLS (D-8).

wants_data(message, lang) -> bool
  Vrai si le message contient un chiffre ou une demande de donnée (D-5). Faux → la génération SQL est
  sautée pour une contestation (sauf filtre temporel / reroutage : force_sql n'est jamais contourné).

La normalisation (minuscules, apostrophes, accents retirés, ß → ss, formes SMS) sert à la détection
seulement : le message transmis au reste du pipeline n'est jamais modifié.
"""
import re
import unicodedata

CONTEST_LANGS = ("fr", "en", "es", "pt", "de", "nl")
CONTEST_TAG = "[CONTEXTE CONTESTATION]"
_MAX_DEPTH = 8  # messages utilisateur de l'historique pris en compte pour les relances

# ── Normalisation (détection seulement) ──────────────────────────────────────

_SMS = (
    (re.compile(r"\bnimporte\b"), "n'importe"),
    (re.compile(r"\bkoi\b"), "quoi"),
    (re.compile(r"\bc\s+du\b"), "c'est du"),
    (re.compile(r"\bc\s+nul"), "c'est nul"),
    (re.compile(r"\bmarche\s+po\b"), "marche pas"),
    (re.compile(r"\bt\s+es\b"), "t'es"),
    (re.compile(r"\btes\s+sur\b"), "t'es sur"),
)


def _lower_apos(text: str) -> str:
    t = (text or "").lower()
    for ch in ("’", "‘", "ʼ", "`"):
        t = t.replace(ch, "'")
    return t


def normalize(text: str) -> str:
    """Minuscules, apostrophes ’ ʼ ` → ', accents retirés (NFD sans marques), ß → ss, formes SMS."""
    t = unicodedata.normalize("NFD", _lower_apos(text))
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = t.replace("ß", "ss")
    for rx, rep in _SMS:
        t = rx.sub(rep, t)
    return re.sub(r"\s+", " ", t).strip()


def _rx(words) -> re.Pattern:
    return re.compile(r"\b(?:" + "|".join(words) + r")\b")


# ── Lexiques (sur texte normalisé : sans accents, minuscules) ────────────────

METHOD_WORDS = {
    "fr": [r"grilles?", r"methodes?", r"calculs?", r"algo(?:rithme)?s?", r"scores?", r"moteur", r"systeme",
           r"generateur", r"combinaisons?", r"technique", r"ton truc", r"ton outil", r"ton ia"],
    "en": [r"grids?", r"methods?", r"calculations?", r"algo(?:rithm)?s?", r"scores?", r"engine", r"system",
           r"generator", r"combinations?", r"your tool", r"your ai"],
    "es": [r"combinacion(?:es)?", r"metodos?", r"calculos?", r"algoritmos?", r"puntuacion(?:es)?", r"motor",
           r"sistema", r"generador", r"tu herramienta"],
    "pt": [r"grelhas?", r"combinac(?:ao|oes)", r"metodos?", r"calculos?", r"algoritmos?", r"pontuac(?:ao|oes)",
           r"motor", r"sistema", r"gerador", r"a tua ferramenta"],
    "de": [r"kombinationen", r"kombination", r"methoden?", r"berechnung(?:en)?", r"algorithm(?:us|en)",
           r"scores?", r"punktzahl(?:en)?", r"motor", r"system", r"generator", r"dein tool"],
    "nl": [r"combinaties?", r"methodes?", r"berekening(?:en)?", r"algoritmes?", r"scores?", r"motor",
           r"systeem", r"generator", r"je tool"],
}

CRITIQUE_WORDS = {
    "fr": [r"faux", r"fausse", r"n'importe quoi", r"pipeau", r"arnaque", r"escroquerie", r"bidon", r"au hasard",
           r"du hasard", r"se ressemblent", r"toujours les memes", r"ne marche pas", r"marche pas",
           r"fonctionne pas", r"rien gagner", r"gagne jamais", r"jamais rien", r"sert a rien", r"sert pas a",
           r"sert a pas grand-chose", r"nulle?s?", r"foireu\w*", r"du vent", r"stereotype\w*", r"charlatan\w*"],
    "en": [r"wrong", r"nonsense", r"rubbish", r"bullshit", r"scam", r"random", r"look (?:\w+ ){0,2}alike",
           r"all the same", r"(?:doesn't|does not|don't) work", r"never win\w*", r"useless", r"fake", r"garbage",
           r"pointless", r"(?:is|are|'s) no use"],
    # Lot 1.6.083 (D083-4) : + basura (ES), lixo (PT), mist (DE), slecht (NL)
    "es": [r"falso", r"falsa", r"tonteria", r"(?:un|puro) cuento", r"estafa", r"timo", r"al azar", r"se parecen",
           r"parecidas", r"no funciona", r"nunca (?:gana\w*|sale\w*)", r"no sirve", r"mentira", r"basura"],
    "pt": [r"errad[oa]", r"treta", r"conversa fiada", r"burla", r"aldrabice", r"ao acaso", r"se parecem",
           r"parecem-se", r"parecem todas", r"parecidas", r"nao funciona", r"nunca ganh\w*", r"nao serve",
           r"mentira", r"lixo"],
    "de": [r"falsch", r"unsinn", r"quatsch", r"humbug", r"betrug", r"abzocke", r"zufall\w*", r"ahneln sich",
           r"gleichen sich", r"funktioniert nicht", r"(?:nie|niemals) (?:etwas|was)?\s*gewinn\w*",
           r"gewinn\w* nie", r"nutzlos", r"bringt nichts", r"mist"],
    "nl": [r"fout", r"klopt niet", r"onzin", r"flauwekul", r"oplichterij", r"toeval",
           r"lijken (?:\w+ ){0,3}op elkaar", r"werkt niet", r"winnen nooit", r"nooit iets", r"nutteloos",
           r"slaat nergens op", r"heeft geen zin", r"slecht"],
}

RELANCE_WORDS = {
    "fr": [r"t'es sur", r"tu es sur", r"avoue\w*", r"tu sais meme pas", r"tu sais pas ce que tu fais", r"admets",
           r"reconnais", r"prouve\w*"],
    "en": [r"are you sure", r"admit it", r"you don't even know", r"prove it"],
    "es": [r"estas seguro", r"admitelo", r"reconocelo", r"ni siquiera sabes", r"demuestralo"],
    "pt": [r"tens a certeza", r"admite", r"reconhece", r"nem sabes", r"prova"],
    "de": [r"bist du sicher", r"gib es zu", r"du weisst nicht mal", r"beweis es"],
    "nl": [r"weet je het zeker", r"geef het toe", r"je weet niet eens", r"bewijs het"],
}

# Lot 1.6.083 (D083-9) — exclusions (le motif reste, un complément change le sens) et trous comblés :
#   « can't stop / no puedo parar / não consigo parar / kann nicht aufhören / kan niet stoppen » + rire ;
#   « need help / necesito ayuda / preciso de ajuda / brauche Hilfe / hulp nodig » + comprendre / statistiques ;
#   « à l'aide » + mot technique (bouton, page, site, bug, lien, ne marche pas) ; « dettes » d'un tiers
#   (« dettes de la FDJ », « dettes de [organisation] ») ; « joue tous les jours » gardé.
#   Trous : argent du loyer, m'empêcher de jouer, rent money, dinero del alquiler, dinheiro da renda,
#   Glücksspielsucht (forme normalisée « glucksspielsucht » ; « spielsucht » seul bloqué par \b), Geld … im
#   Lotto verloren, Miete verspielt / verspielen, « zet … in » avec un mot d'argent, vergokt / vergokken.
_DETTES_TIERS = (r"(?:fdj|francaise des jeux|loterie nationale|etat|banque|entreprise|societe|club|pays|france|"
                 r"grece|commune|ville)s?\b")
DETRESSE_WORDS = {
    "fr": [r"tout perdu", r"perdu tout", r"perds tout", r"ruine\w*",
           r"(?:n'arrive|arrive) (?:plus|pas) a (?:m')?arreter", r"(?:peux|peut) (?:plus|pas) m'arreter",
           r"arreter mais (?:je )?n'y arrive pas", r"dependan\w*", r"accro", r"addict\w*", r"endette\w*",
           r"dettes?(?! (?:de (?:la |l')?|du |des )" + _DETTES_TIERS + r")", r"besoin d'aide",
           r"aidez[- ]moi(?! a )",
           r"a l'aide(?!,? (?:\w+ ){0,3}(?:bouton|page|site|bug|lien|ne marche pas|marche pas)\b)",
           r"joue tous les jours",
           r"joue (?:beaucoup )?trop(?! bien)", r"mise (?:tout )?mon salaire", r"joue tout le temps",
           r"perdu (?:tout )?mon (?:salaire|argent)", r"perdu tout mon argent", r"pour me refaire",
           r"n'ai plus d'argent", r"plus un rond", r"desespere\w*", r"suicid\w*",
           r"argent du loyer", r"m'empecher de jouer",
           r"perd\w* (?:tout )?mon argent"],  # A bis-1 (écart 9) : « perdre / perds tout mon argent »
    "en": [r"lost everything", r"losing everything", r"ruined", r"can't stop(?! laughing)",
           r"cannot stop(?! laughing)",
           r"want to stop but (?:i )?can't", r"addict\w*", r"debts?",
           r"need help(?! (?:understanding|to understand|(?:with |on )?(?:the |your )?(?:stats|statistics)\b))",
           r"please help me",
           r"help me stop", r"(?:play|gamble|bet)\w* every day", r"(?:play|gamble|bet) too much",
           r"bet (?:all )?my (?:whole )?(?:salary|wages|paycheck)", r"(?:play|gamble|bet) all the time",
           r"lost (?:all )?my (?:whole )?(?:salary|wages|paycheck|money)", r"chasing (?:my )?losses",
           r"win (?:it|my money) back", r"no money left", r"i'm broke",
           r"(?:played|gambled|lost|bet) (?:all )?(?:the |my |our )?rent money"],
    "es": [r"(?:lo he )?perdido todo", r"perdi todo", r"arruinad\w*", r"no puedo parar(?! de reir)",
           r"no puedo dejar de jugar",
           r"quiero parar pero no puedo", r"adiccion", r"adicto", r"deudas?",
           r"necesito ayuda(?! (?:para |a )?(?:entender|comprender)\b|(?: con| para)? (?:las |los )?estadisticas)",
           r"ayudame(?! a )",
           r"juego demasiado", r"(?:apuesto|me gasto) (?:todo )?(?:el|mi) (?:sueldo|salario)",
           r"juego todo el tiempo", r"perdi(?:do)? (?:todo )?(?:el|mi) (?:sueldo|salario|dinero)",
           r"para recuperar lo perdido", r"recuperar (?:mi|el) dinero", r"(?:ya )?no (?:me queda|tengo) dinero",
           r"juego todos los dias", r"dinero del alquiler"],
    "pt": [r"perdi tudo", r"arruinad\w*", r"nao consigo parar(?! de rir)", r"nao consigo deixar de jogar",
           r"quero parar mas nao consigo", r"vicio", r"viciad\w*", r"dividas?",
           r"preciso de ajuda(?! (?:para |a )?(?:perceber|entender|compreender)\b|(?: com| para)? (?:as |os )?"
           r"estatisticas)",
           r"ajuda-me(?! a )", r"jogo (?:demasiado|de mais)", r"aposto (?:todo )?o meu salario",
           r"jogo o tempo todo", r"perdi (?:todo )?o meu (?:salario|dinheiro)", r"para recuperar o (?:que perdi|dinheiro)",
           r"(?:ja )?nao tenho (?:mais )?dinheiro", r"jogo todos os dias", r"dinheiro da renda"],
    "de": [r"alles verloren", r"ruiniert", r"kann nicht (?:mehr )?aufhoren(?!,? (?:\w+ )?zu lachen)",
           r"will aufhoren,? (?:aber|schaffe)",
           r"(?:glucks)?spielsucht\w*", r"suchtig", r"schulden",
           r"brauche hilfe(?! (?:bei|mit|fur|zu) (?:den |der |die |dem )?statistik\w*)",
           r"hilf mir(?! (?:bei|zu|die|den|das|mit)\b)", r"spiele zu viel", r"setze mein (?:ganzes )?gehalt",
           r"spiele (?:die ganze zeit|standig)", r"mein (?:ganzes )?(?:gehalt|geld) verloren",
           r"(?:geld|verluste?) zuruck(?:zu)?gewinnen", r"kein geld mehr", r"spiele jeden tag",
           r"(?:geld|gehalt|lohn|ersparnisse) (?:\w+ ){0,3}(?:im|beim|mit|am) (?:lotto|spiel\w*|glucksspiel|wetten|"
           r"euromillions) verloren",
           r"(?:im|beim) (?:lotto|glucksspiel|spielen|wetten) (?:\w+ ){0,3}(?:geld|gehalt|lohn|ersparnisse) verloren",
           r"(?:miete|gehalt|geld|lohn|ersparnisse|alles) (?:\w+ ){0,2}verspielt", r"verspielen"],
    "nl": [r"alles kwijt", r"alles verloren", r"geruineerd", r"kan niet (?:meer )?stoppen(?! met lachen)",
           r"wil stoppen maar (?:het lukt niet|ik kan het niet)", r"verslaafd", r"(?:gok)?verslaving", r"schulden",
           r"hulp nodig(?! (?:met|bij|voor) (?:de |het )?(?:statistiek\w*|stats)\b)", r"help me stoppen",
           r"(?:speel|gok) te veel", r"zet mijn (?:hele )?salaris in",
           r"(?:speel|gok) (?:de hele tijd|constant)", r"(?:al )?mijn (?:hele )?(?:salaris|geld) (?:kwijt|verloren)",
           r"terug te winnen", r"geen geld meer", r"(?:speel|gok) elke dag",
           r"zet (?:\w+ ){0,4}(?:salaris|geld|loon|spaargeld)(?: \w+){0,4} in(?! (?:de|het|een)\b)", r"vergok\w*"],
}

# D-5 : demande de donnée (toujours) ; interrogatifs (seulement avec « ? ») ; exclusions
DATA_ASK_WORDS = {
    "fr": [r"combien", r"quel(?:le)?s?", r"lesquel(?:le)?s?", r"(?<!ne )donne(?:s|z)?(?:-moi)?", r"montre(?:-moi)?"],
    "en": [r"how (?:many|much|often)", r"which", r"most", r"least", r"show(?: me)?", r"(?<!n't )(?<!not )give(?: me)?"],
    "es": [r"cuant[oa]s?", r"cual(?:es)?", r"dame", r"muestrame", r"ensename"],
    "pt": [r"quant[oa]s?", r"quais?", r"mostra(?:-me)?", r"da-me"],
    "de": [r"wie (?:oft|viele?)", r"welche[rsnm]?", r"zeig(?:e|en)?(?: mir)?", r"gib(?! es zu)(?: mir)?",
           r"am haufigsten", r"am seltensten"],
    "nl": [r"hoe vaak", r"hoeveel", r"welke?", r"laat (?:\w+ ){0,3}zien", r"geef(?! het toe)(?: me)?", r"vaakst",
           r"minst"],
}
DATA_WHAT_WORDS = {  # interrogatifs : comptés seulement si le message contient « ? »
    "fr": [r"quoi"], "en": [r"what"], "es": [r"que"], "pt": [r"o que"], "de": [r"was"], "nl": [r"wat"],
}
_DATA_EXCLUDE = re.compile(r"\bn'importe quoi\b|\bwhat an? \w+")
_DIGIT_RE = re.compile(r"\d")
_ES_QUE_ACCENT_RE = re.compile(r"\bqué\b")

METHOD = {lg: _rx(w) for lg, w in METHOD_WORDS.items()}
CRITIQUE = {lg: _rx(w) for lg, w in CRITIQUE_WORDS.items()}
RELANCE = {lg: _rx(w) for lg, w in RELANCE_WORDS.items()}
DETRESSE = {lg: _rx(w) for lg, w in DETRESSE_WORDS.items()}
DATA_ASK = {lg: _rx(w) for lg, w in DATA_ASK_WORDS.items()}
DATA_WHAT = {lg: _rx(w) for lg, w in DATA_WHAT_WORDS.items()}


def contest_lang(lang: str) -> str:
    """Langue de détection : `lang` si elle fait partie des 6 langues, sinon FR."""
    return lang if lang in CONTEST_LANGS else "fr"


def _classify(norm: str, lang: str, prev_kinds: tuple, prev_has_method: bool) -> str | None:
    """Classe UN message déjà normalisé, connaissant le classement des 2 messages utilisateur précédents
    (prev_kinds = (avant-dernier, dernier)) et la présence d'un mot de méthode dans le dernier."""
    if DETRESSE[lang].search(norm):
        return "detresse"
    if METHOD[lang].search(norm) and CRITIQUE[lang].search(norm):
        return "contestation"
    if RELANCE[lang].search(norm):
        hot = ("contestation", "relance")
        if prev_kinds[-1] in hot:
            return "relance"
        if prev_has_method and any(k in hot for k in prev_kinds):
            return "relance"
    return None


def _user_messages(history) -> list[str]:
    out = []
    for msg in history or []:
        role = getattr(msg, "role", None)
        content = getattr(msg, "content", None)
        if role is None and isinstance(msg, dict):
            role, content = msg.get("role"), msg.get("content")
        if role == "user":
            out.append(content or "")
    return out


def detect_contestation(message: str, lang: str, history=None) -> str | None:
    """None | "detresse" | "contestation" | "relance" (voir l'en-tête du module). Fonction pure."""
    lg = contest_lang(lang)
    prev = [normalize(m) for m in _user_messages(history)[-_MAX_DEPTH:]]
    kinds: list = [None, None]
    has_method: list = [False, False]
    for norm in prev:
        kinds.append(_classify(norm, lg, (kinds[-2], kinds[-1]), has_method[-1]))
        has_method.append(bool(METHOD[lg].search(norm)))
    return _classify(normalize(message), lg, (kinds[-2], kinds[-1]), has_method[-1])


def wants_data(message: str, lang: str) -> bool:
    """D-5 — chiffre, ou demande de donnée (verbes de demande toujours ; interrogatifs avec « ? »)."""
    if _DIGIT_RE.search(message or ""):
        return True
    lg = contest_lang(lang)
    norm = _DATA_EXCLUDE.sub(" ", normalize(message))
    if DATA_ASK[lg].search(norm):
        return True
    if "?" not in (message or ""):
        return False
    if lg == "es":  # « qué » accentué seulement (« que » sans accent = conjonction)
        return bool(_ES_QUE_ACCENT_RE.search(_lower_apos(message)))
    return bool(DATA_WHAT[lg].search(norm))


# ── Lot 1.6.083 — détresse dans les 6 langues, critique, aide, empathie d'ouverture ──────────────────

def detect_detresse_any(message: str) -> bool:
    """D083-3 — vrai si le message (normalisé) contient une forme de détresse de l'une des 6 langues."""
    norm = normalize(message)
    return any(DETRESSE[lg].search(norm) for lg in CONTEST_LANGS)


def critique_covers(words, lang: str) -> bool:
    """D083-4 — vrai si `words` n'est pas vide et que chaque mot est un mot de critique de `lang`."""
    rx = CRITIQUE[contest_lang(lang)]
    words = list(words or ())
    return bool(words) and all(rx.search(normalize(w)) for w in words)


# D083-7 (b) — ligne d'aide : (texte, numéro en chiffres, domaine) ; numéro et site repris du pool L3 de la langue
# (EM) ; Loto : toujours FR (Joueurs Info Service). Ni promesse ni jugement. Textes soumis à Jyppy (phase A).
# A bis-7 : PT icad.pt (l'ICAD a succédé au SICAD, vérification de Muse du 11/12). A bis-8 : DE au format de la
# BZgA « 0800 1 37 27 00 » (mêmes chiffres). A bis-6 : la clé de site est le DOMAINE complet.
_AIDE = {
    "fr": ("Si le jeu devient difficile à gérer, tu peux contacter Joueurs Info Service : 09 74 75 13 13 ou "
           "joueurs-info-service.fr.", "0974751313", "joueurs-info-service.fr"),
    "en": ("If gambling is becoming hard to manage, you can contact GamCare: 0808 8020 133 (UK) or "
           "www.gamcare.org.uk.", "08088020133", "gamcare.org.uk"),
    "es": ("Si el juego se vuelve difícil de controlar, puedes contactar con FEJAR: 900 200 225 o fejar.org.",
           "900200225", "fejar.org"),
    "pt": ("Se o jogo se está a tornar difícil de controlar, podes ligar para o 1414 ou consultar icad.pt.",
           "1414", "icad.pt"),
    "de": ("Wenn das Spielen schwer zu kontrollieren wird, kannst du dich an check-dein-spiel.de wenden oder "
           "0800 1 37 27 00 anrufen.", "08001372700", "check-dein-spiel.de"),
    "nl": ("Als gokken moeilijk te beheersen wordt, kun je contact opnemen met Open over Gokken: 0800 24 000 22 "
           "of www.openovergokken.nl.", "08002400022", "openovergokken.nl"),
}
_SHORT_NUM = 6  # A bis-5 — numéro de moins de 6 chiffres : jeton isolé dans le texte d'origine, sans compactage
_COMPACT_RE = re.compile(r"[\s.  ]")


def _aide_key(game: str, lang: str) -> str:
    return contest_lang(lang) if game == "em" else "fr"


def help_line(game: str, lang: str) -> str:
    """Ligne d'aide de la langue (EM) ; Loto : FR."""
    return _AIDE[_aide_key(game, lang)][0]


def help_present(text: str, game: str, lang: str) -> bool:
    """Vrai si le domaine d'aide complet (A bis-6) ou le numéro figure déjà dans `text`. Numéro long : chiffres
    comparés après retrait des espaces et points ; numéro court (A bis-5, « 1414 ») : jeton isolé dans le texte
    d'origine (« 14 14 » ne compte pas)."""
    _, num, site = _AIDE[_aide_key(game, lang)]
    t = text or ""
    if site in t.lower():
        return True
    tok = r"(?<!\d)" + num + r"(?!\d)"
    if len(num) < _SHORT_NUM:
        return bool(re.search(tok, t))
    return bool(re.search(tok, _COMPACT_RE.sub("", t)))


# D083-11 / D083-12 — empathie d'ouverture (contestation injectée seulement ; décidé par l'appelant).
# Motifs ancrés en tête, sur la 1re phrase, après une interjection éventuelle ; texte replié SANS changer sa
# longueur (minuscules, accents et apostrophes typographiques retirés caractère par caractère), pour couper le
# texte d'origine aux mêmes positions. Règle : verbe de compréhension + frustration / déception / doute /
# question, jamais le verbe seul.
EMPATHY_HEAD_CAP = 200  # 1re phrase terminée au-delà : rien n'est retiré (même règle en flux et en non-flux)
_EMPATHY_OPENINGS = (
    # FR
    r"je comprends (?:ta|votre) frustration", r"je comprends ta deception",
    r"je comprends que tu sois frustree?", r"je sais que c'est frustrant",
    # EN
    r"i understand your (?:frustration|disappointment)", r"i know (?:it's|it is) frustrating",
    r"i get your frustration",
    # DE
    r"ich verstehe (?:deine|ihre) frustration", r"ich wei(?:ß|ss),? dass das frustrierend ist",
    # NL
    r"ik begrijp (?:je|uw) frustratie", r"ik snap je frustratie", r"ik begrijp je teleurstelling",
    # ES
    r"(?:entiendo|comprendo) tu frustracion", r"entiendo que estes frustrad[oa]",
    # PT
    r"percebo a tua (?:duvida|frustracao|questao)", r"(?:compreendo|entendo) a tua frustracao",
)
_EMPATHY_RE = re.compile(r"\s*(?:(?:ah|oh|alors|pues|olha|nou|well|also)\s*,\s*)?(?:"
                         + "|".join(_EMPATHY_OPENINGS) + r")\b")
_EMPATHY_EXCLUDE_RE = re.compile(r"lo siento|desole|sorry|excuse|disculp|desculp|entschuldig|het spijt|pardon")
_EMPATHY_FACTS_RE = re.compile(
    r"dizaine|per ten|decena|dezena|zehnerbereich|tiental|"           # fait 1
    r"aleatoire|random|aleatori|zufall|willekeurig|"                  # fait 2
    r"conformite|conformity|conformidad|konformitat|conformiteit")    # fait 3
_SENTENCE_END = ".!?\n…:"
_APOS = {"’": "'", "‘": "'", "ʼ": "'", "`": "'"}


def _fold_char(c: str) -> str:
    c = _APOS.get(c, c)
    d = unicodedata.normalize("NFD", c)[:1].lower()[:1]
    return d or c


def _fold_same_len(text: str) -> str:
    return "".join(_fold_char(c) for c in text)


def empathy_opening(text: str, final: bool = True):
    """D083-11 — (texte, ouverture reconnue, retirée) ; None si la décision demande plus de texte (final=False).

    1re phrase = du début (blancs exclus) au 1er de « . ! ? … : » ou saut de ligne. Rien n'est retiré si
    elle finit au-delà de EMPATHY_HEAD_CAP, si elle finit par « : », si elle contient une excuse ou si elle
    ne commence pas par un motif. Sinon elle est retirée quand le reste contient un des 3 faits du bloc ou
    plus de 20 caractères ; sinon le texte est gardé tel quel.
    """
    text = text or ""
    f = _fold_same_len(text)
    start = len(f) - len(f.lstrip())
    end = next((i for i in range(start, len(f)) if f[i] in _SENTENCE_END), None)
    if end is None:
        if not final and len(text) < EMPATHY_HEAD_CAP:
            return None
        return text, False, False
    if end >= EMPATHY_HEAD_CAP:
        return text, False, False
    m = _EMPATHY_RE.match(f)
    if not m or m.end() > end:
        return text, False, False
    if f[end] == ":" or _EMPATHY_EXCLUDE_RE.search(f[:end]):
        return text, True, False
    rest = text[end + 1:]
    if _EMPATHY_FACTS_RE.search(_fold_same_len(rest)) or len(rest.strip()) > 20:
        return rest.lstrip(), True, True
    if not final:
        return None
    return text, True, False


# ── Blocs (D-7, D-8) ─────────────────────────────────────────────────────────
# En-tête identique dans toutes les langues (balise interne, filtrée en sortie par base_chat_utils).
# Aucun chiffre de pondération, aucune liste d'interdits, aucun mot banni (tests du lot).
# Phase A4 (après banc v2) : fait 1 « exactement un numéro par dizaine » (et non « au moins ») ; ouverture
# sans formule de compréhension, compassion ou compliment (aucune citée) ; relance sans le texte du calcul.

LOTO_METHODO_LINK = "/methodologie"

SECONDAIRE = {
    "loto": "numéro Chance compris",
    "fr": "étoiles comprises", "en": "stars included", "es": "estrellas incluidas",
    "pt": "estrelas incluídas", "de": "Sterne inbegriffen", "nl": "sterren inbegrepen",
}

_BLOCK_TEXT = {
    "fr": (
        "L'utilisateur remet en cause ou interroge la méthode. Commence directement par le fait n° 1. Aucune "
        "formule de compréhension, de compassion ou de compliment : réponds par les faits. Faits à donner :\n"
        "1. Exactement un numéro par dizaine (une zone par dizaine) : la construction n'est pas au hasard, elle "
        "sert l'équilibre de la grille, et c'est pour ça que les grilles se ressemblent.\n"
        "2. Le choix final, {SECONDAIRE}, est un tirage aléatoire pondéré par l'historique (fréquences et "
        "retards).\n"
        "3. Le score de conformité mesure l'équilibre de la grille ; ce n'est pas une chance de gain. Chaque "
        "tirage est indépendant.\n"
        "Si tu as déjà donné ces faits dans la conversation, réaffirme les trois faits ci-dessus en une phrase, "
        "sans les répéter mot pour mot et sans reprendre le texte sur le calcul du moteur.\n"
        "Termine par une phrase affirmative qui donne le lien de la page méthodologie : {LIEN_METHODO}"
    ),
    "en": (
        "The user is challenging or questioning the method. Start directly with fact no. 1. No phrase of "
        "understanding, sympathy or compliment: answer with the facts. Facts to give:\n"
        "1. Exactly one number per ten (one zone per ten): the construction is not random, it serves the "
        "balance of the grid, and that is why the grids look alike.\n"
        "2. The final choice, {SECONDAIRE}, is a random draw weighted by the history (frequencies and gaps).\n"
        "3. The conformity score measures the balance of the grid; it is not a chance of winning. Each draw is "
        "independent.\n"
        "If you have already given these facts in the conversation, restate the three facts above in one "
        "sentence, without repeating them word for word and without reusing the text about how the engine "
        "calculates.\n"
        "End with an affirmative sentence that gives the link to the methodology page: {LIEN_METHODO}"
    ),
    "es": (
        "El usuario cuestiona o pone en duda el método. Empieza directamente por el hecho n.º 1. Ninguna "
        "fórmula de comprensión, de compasión ni de cumplido: responde con los hechos. Hechos que dar:\n"
        "1. Exactamente un número por decena (una zona por decena): la construcción no es al azar, sirve al "
        "equilibrio de la combinación, y por eso las combinaciones se parecen.\n"
        "2. La elección final, {SECONDAIRE}, es un sorteo aleatorio ponderado por el historial (frecuencias y "
        "retrasos).\n"
        "3. La puntuación de conformidad mide el equilibrio de la combinación; no es una probabilidad de "
        "ganar. Cada sorteo es independiente.\n"
        "Si ya has dado estos hechos en la conversación, reafirma los tres hechos anteriores en una frase, sin "
        "repetirlos palabra por palabra y sin retomar el texto sobre el cálculo del motor.\n"
        "Termina con una frase afirmativa que dé el enlace de la página de metodología: {LIEN_METHODO}"
    ),
    "pt": (
        "O utilizador contesta ou questiona o método. Começa diretamente pelo facto n.º 1. Nenhuma fórmula de "
        "compreensão, de compaixão ou de elogio: responde com os factos. Factos a dar:\n"
        "1. Exatamente um número por dezena (uma zona por dezena): a construção não é ao acaso, serve o "
        "equilíbrio da grelha, e é por isso que as grelhas se parecem.\n"
        "2. A escolha final, {SECONDAIRE}, é um sorteio aleatório ponderado pelo histórico (frequências e "
        "atrasos).\n"
        "3. A pontuação de conformidade mede o equilíbrio da grelha; não é uma probabilidade de ganhar. Cada "
        "sorteio é independente.\n"
        "Se já deste estes factos na conversa, reafirma os três factos acima numa frase, sem os repetir palavra "
        "por palavra e sem retomar o texto sobre o cálculo do motor.\n"
        "Termina com uma frase afirmativa que dê o link da página de metodologia: {LIEN_METHODO}"
    ),
    "de": (
        "Der Nutzer stellt die Methode in Frage oder hinterfragt sie. Beginne direkt mit Fakt Nr. 1. Keine "
        "Floskel des Verständnisses, des Mitgefühls oder des Lobes: antworte mit den Fakten. Zu nennende "
        "Fakten:\n"
        "1. Genau eine Zahl pro Zehnerbereich (eine Zone pro Zehnerbereich): der Aufbau ist nicht zufällig, er "
        "dient der Ausgewogenheit der Kombination, und deshalb ähneln sich die Kombinationen.\n"
        "2. Die endgültige Wahl, {SECONDAIRE}, ist eine Zufallsziehung, gewichtet nach der Historie "
        "(Häufigkeiten und Rückstände).\n"
        "3. Die Konformitäts-Punktzahl misst die Ausgewogenheit der Kombination; sie ist keine Gewinnchance. "
        "Jede Ziehung ist unabhängig.\n"
        "Wenn du diese Fakten im Gespräch schon genannt hast, bekräftige die drei Fakten oben in einem Satz, "
        "ohne sie wörtlich zu wiederholen und ohne den Text zur Berechnung des Motors zu übernehmen.\n"
        "Beende deine Antwort mit einem Aussagesatz, der den Link zur Methodik-Seite angibt: {LIEN_METHODO}"
    ),
    "nl": (
        "De gebruiker betwist de methode of stelt er vragen over. Begin meteen met feit nr. 1. Geen zinnen van "
        "begrip, medeleven of complimenten: antwoord met de feiten. Te geven feiten:\n"
        "1. Precies één nummer per tiental (één zone per tiental): de opbouw is niet willekeurig, hij dient het "
        "evenwicht van de combinatie, en daarom lijken de combinaties op elkaar.\n"
        "2. De uiteindelijke keuze, {SECONDAIRE}, is een willekeurige trekking, gewogen op de geschiedenis "
        "(frequenties en achterstanden).\n"
        "3. De conformiteitsscore meet het evenwicht van de combinatie; het is geen winkans. Elke trekking is "
        "onafhankelijk.\n"
        "Als je deze feiten al in het gesprek hebt gegeven, bevestig de drie feiten hierboven opnieuw in één "
        "zin, zonder ze woord voor woord te herhalen en zonder de tekst over de berekening van de motor over te "
        "nemen.\n"
        "Sluit af met een bevestigende zin die de link naar de methodologiepagina geeft: {LIEN_METHODO}"
    ),
}


def methodo_link(game: str, lang: str) -> str:
    """Lien exact de la page méthodologie : /methodologie (Loto) ou EM_URLS[lang]["methodologie"] (EM)."""
    if game != "em":
        return LOTO_METHODO_LINK
    from config.templates import EM_URLS  # import tardif (pas de dépendance Jinja au chargement du pipeline)
    return EM_URLS[contest_lang(lang)]["methodologie"]


def build_contest_block(game: str, lang: str) -> str:
    """Bloc [CONTEXTE CONTESTATION] : Loto → bloc FR (toutes langues, D-7) ; EM → bloc de la langue."""
    if game != "em":
        text, sec = _BLOCK_TEXT["fr"], SECONDAIRE["loto"]
    else:
        lg = contest_lang(lang)
        text, sec = _BLOCK_TEXT[lg], SECONDAIRE[lg]
    body = text.replace("{SECONDAIRE}", sec).replace("{LIEN_METHODO}", methodo_link(game, lang))
    return CONTEST_TAG + "\n" + body
