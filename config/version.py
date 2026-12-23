"""
Configuration centralisée des versions LotoIA.
Tous les fichiers du projet DOIVENT importer depuis ce module.
"""
import os
from datetime import date

# LOT 1.6.089 - news "voeux de Noel" (24/12/2026) : nouvel article en tete et en vedette de /news et des 6 pages
# news EM (6 msgid x 6 .po + .pot, a la main), NewsArticle en tete du JSON-LD, simple lien vers le film YouTube
# (aucune video integree). LAST_NEWS_DATE et VERSION_DATE 2026-12-24. Rien d'autre ne change.

# LOT 1.6.088 - organismes et horaires d'aide, autorites de controle, liens et typographie des pages publiques
# (audit P1 du 22/12, decisions Jyppy D1 a D11 du 22/12). D1 : Joueurs Info Service, telephone 7j/7 8h-23h, chat
# 7j/7 12h-19h (7 pages FR). D2 : une ligne d'aide par pays (avertissement et mentions EM), PT ICAD, DE BIOG.
# D3 : FAQ EM, 2 msgid remplaces (horaires du telephone, chat) x 6 langues. D4 : age legal NL (18 / 21 ans en
# Belgique). D5 / D6 : autorites de protection des donnees par langue (mentions, cookies EM). D7 : accents et
# accords (disclaimer, cookies, mentions EM, heros PT/ES/DE/NL). D8 : guides Firefox FR et PT. D9 : js_i18n PT.
# D11 : dates des pages legales modifiees. Confidentialite inchangee. Aucun prompt, aucun service, aucun SQL.
# Complement : EN Irlande du Nord (Dunlewey) et nouvelle ecriture du numero gallois ; DE Suisse et Autriche (aide,
# autorites) ; NL Belgique a l'accueil ; trois dates du plan du site (routes/sitemap.py).
# VERSION_DATE 2026-12-23.

# LOT 1.6.087 - chatbot EM : etoile precise citee + libelles internes FR hors FR (audit P1 du 20/12, decisions
# Jyppy D1 a D7 du 20/12). P1 : etoile precise citee ("etoile N", "star N", "ster N"..., dans la plage ou
# non) -> aucune intention de classement ni de categorie en Phase 3 (raccourci etoiles et motifs generiques) ;
# la question va a la Phase 1 (fiche de l'etoile) ou a la Phase OOR. P6 (D4) : FR "le N en etoile" et NL
# "N als ster" -> etoile N (hors plage : voie hors plage etoile, jamais la boule N). P4 (D3) : lignes
# "libelle interne FR : valeur" (Numero, Frequence, Ecart actuel, Categorie, Derniere apparition,
# Pourcentage ; Type et Rang juste apres) retirees si la langue de la reponse est connue et differente de
# fr, texte entier et flux (StreamBuffer), hors _INTERNAL_TAGS_PATTERNS (verrou des 58 inchange).
# Aucun prompt, aucun .po, aucun SQL, aucune variable. VERSION_DATE 2026-12-20.

# LOT 1.6.086 - cosmetique (inventaire P1 du 19/12, decisions Jyppy Q1 a Q8, puis option B et pause du 19/12).
# Carte du haut des deux accueils (/accueil Loto, accueil EM 6 langues) : mascotte du 084 en <picture>, WebP
# refaits a partir du PNG (hybride-mascotte-480 / -640.webp, transparence conservee, ?v=1), repli
# hybride-chatbot-lotoia.png?v=2, width/height 640x542, border-radius retire ; C1 : flex-shrink et order
# portes par .pedagogy-card > picture. Section du bas "Moteur HYBRIDE" : derives 480x320 / 960x640 des
# masters valides (hybride-loto-*, hybride-em-*, ?v=1, srcset + sizes) a la place d'og-image affichee ;
# og:image / twitter:image et fichiers og-image.* inchanges ; EM : mise en page portee par
# .hybride-visual > picture. Anciens hybride-chatbot-lotoia .webp / .jpg intacts, non references par les
# accueils. Index (launcher) : intro V2 inchangee a l'octet. Rideaux index <-> modules (regle Jyppy R1 a R6) :
# ui/static/rideaux.js (?v=1) ferme (#0a0e1a, 1.3s) au clic sur une carte de l'index ou sur un lien "/" ou
# "/{lang}" d'une page module, tient 0.5s rideaux fermes (HOLD_MS), pose le marqueur sessionStorage
# lotoia_rideau puis navigue ; les 3 pages d'arrivee (index, /accueil, accueil EM) lisent le marqueur
# (< 15 s) dans le <head>, voilent la page (filet CSS 2.5s) et ouvrent ; retour index sans intro V2 ;
# reduced-motion, modificateurs, clic milieu et bfcache sans rideau. Aucun prompt, aucun .po.
# VERSION_DATE 2026-12-19.

# LOT 1.6.085 - Text-to-SQL (audit P1 du 15/12, decisions Jyppy D2 a D4 et Q1 a Q4). Validateur : tete
# parenthesee acceptee, WITH refuse, ORDER BY / LIMIT avant UNION de niveau 0 refuses, parentheses
# desequilibrees refusees ; _ensure_limit au niveau 0 seulement ; causes SqlNoSqlCoerced / SqlRejected* dans
# error_detail ; garde « aucune donnee calculee » apres NO_SQL / REJECTED (6 langues). Prompts SQL : regle
# UNION + exemple, faits dates retires (Loto), MySQL 8.4 ; prompts de chat : repli etendu aux statistiques.

# LOT 1.6.084 - artefacts UI en mode nuit (decisions Jyppy du 12/12 13:58). Aucun prompt, aucun .po,
# aucun JS hors simulateur-em.js (span etoile). Bandeau or #a16207 (EM opaque a 100 %, Loto version RO-2),
# chiffre #1f2937 sur boules or, etoiles de notation, nuit : nombre de tirages / n de grille / CTA partenaire,
# texte du pitch, console prete, META et modale Loto sombres, info-box scindee, bloc mort legal.css retire,
# script de theme inline en tete de <body> (anti-flash). VERSION_DATE 2026-12-13 (provisoire, phase B).

# LOT 1.6.083 — détresse, insultes, aide, empathie (Release 1.6.083 ; audit P1 du 11/12, décisions Jyppy
# D083-1 à D083-16 du 11/12, variante V2 de la porte A0). Aucun prompt, aucun .po, aucun JS/CSS.
#   Insultes : mots isolés à collision retirés, phrases de rattrapage FR / ES / PT ; contestation prioritaire
#   quand tous les mots d'insulte sont des mots de critique (D083-1, D083-2, D083-4).
#   Détresse : lexique corrigé (exclusions, trous) ; detect_detresse_any (6 langues) avant la phase I ;
#   message en détresse gardé dans l'historique et hors série d'insultes ; sorties I, C, R, SALUTATION,
#   OOR, A-L1 / A-L2 neutralisées, aucune grille ; Phase A en L3 dès la détresse (+ phrases FR addiction et
#   dettes) ; ligne d'aide ajoutée par le code après la réponse du modèle (flux, non-flux, mode strict),
#   dédoublonnée ; journal [DETRESSE] sans texte du message (D083-3, D083-5 à D083-9, D083-16).
#   Empathie d'ouverture retirée en tête des réponses à une contestation (tampon de tête V142.F-bis) ;
#   journal [EMPATHIE_OUVERTURE] sans texte (D083-11, D083-12). VERSION_DATE 2026-12-12 (date du push).
#   Phase A bis (12/12) : « perdre tout mon argent », aucune sortie fixe en détresse sauf A-L3, bouclier
#   historique et série des contestations prioritaires (is_priority_contest), pas de Text-to-SQL en détresse
#   sans demande de donnée, dédoublonnage numéro court / domaine, PT icad.pt, DE « 0800 1 37 27 00 ».

# LOT 1.6.082 — « hungry user » (Release 1.6.082, 10/12/2026 ; audit P1 du 09/12, décisions Jyppy du 09/12
# 08:31). Aucun .po, aucun JS/CSS, aucun prompt SQL. État complet : phase A (D082-1 à 4 ci-dessous),
# A bis (bloc (a) sans numéro froid ; interdits non repris ailleurs ; renvois du bloc (a) vers des en-têtes
# existants), A ter (pas de compliment sur la question, même en ouverture), puis 082 bis :
#   prompts (7) — ouvertures neutres, exceptions « énergie » et « calcul », bloc (a) réécrit (priorité,
#   registre, trois faits, « HYBRIDE … ne prédit rien », exception détresse vers la règle du jeu responsable,
#   sans crochets) ; [JEU RESPONSABLE] et équivalents inchangés (MD5 du HEAD 91c2dc1) ;
#   variante B — services/chat_contestation.py (contestation / relance / détresse, 6 langues) ; bloc
#   [CONTEXTE CONTESTATION] dans le message utilisateur, contexte pédagogique retiré, génération SQL sautée
#   sans demande de donnée, ligne de journal [CONTESTATION] sans texte du message ; noms de section du
#   prompt filtrés en sortie (base_chat_utils.py, nombre de motifs inchangé).
# D082-1 : Phase A — « gagner » isolé (et win / ganar / ganhar / gewinnen / winnen) exempté si le message
#   contient un mot de méthode (grille, méthode, calcul, algorithme, score ; équivalents dans les 5 autres
#   langues) ; phrases toujours prioritaires ; motif « combien … gagner »
#   et équivalents (EN/ES/PT/DE/NL) étendus au verbe intercalé (Loto + EM, listes phrases et fortes).
# D082-2 : pools L1 insultes réécrits (6 langues EM + Loto), même nombre de variantes, sans pique.
# D082-3 : « Gemini 2.0 Flash » / « 300ms » retirés des pools L2 (FR EM, EN EM, Loto).
# D082-4 : 7 prompts actifs — [CONTESTATION DE LA MÉTHODE], [SUIVI DES GRILLES], réponse type
#   chaud / froid, ligne « Insultes ». Définitions chaud / froid existantes non alignées (question ouverte).

# LOT 1.6.081 — Tranche 1, phase A (Release 1.6.081, 09/12/2026 ; audit P1 du 07/12, décisions Jyppy du 08/12).
# Journalisation et observabilité (DJ3) + troncature minimale (DJ5). Aucun prompt, aucun .po, aucun JS/CSS.
# DJ3 : request_id et trace Cloud Logging (logging.googleapis.com/trace) fixés dans AccessLogMiddleware
#   (couche la plus externe) ; RequestIdFilter sur le gestionnaire JSON (journaux services.* compris) ;
#   logging.captureWarnings(True) ; uvicorn --no-access-log (Dockerfile).
# DJ5 : 6 journaux du message entier → message[:80] (chat_pipeline_shared.py) ;
#   chat_stat_check._LINE_LOG_MAX 1000 → 80.

# LOT 1.6.080 — Phase A (Release 1.6.080, 06/12/2026 ; audit P1 du 02/12, décisions Jyppy du 03/12, option A).
# Aucun prompt, aucun .pot régénéré. 6 blocs :
# 1 (D2) : marqueur « moins » (6 langues) prioritaire sur les motifs DESC génériques → frequence_asc ;
#   « du plus au moins » reste DESC (base_chat_detect_correlation.py, Loto + EM).
# 2 (D4-a) : [CONTENU FILTRÉ] ajouté au filtre de sortie (texte entier et flux), 57 → 58 motifs.
# 3 (D11) : get_environment() LOCAL / PROD / STAGING selon la valeur de K_SERVICE ; is_production() inchangé.
# 4 (D13) : contact-form.js branche 429 → clé LI.contact_rate_limit (6 langues), ?v=4 → ?v=5.
# 5 : JSON-LD EM traduits (Dataset méthodologie, msgstr vides a-propos / moteur / news, jobTitle et
#   knowsAbout de a-propos) dans les 5 .po.
# 6 (D17, art. 50(2)) : champ ai_generated (événement SSE final, pitch, META texte / local) et attribut
#   data-ai-generated (7 JS chatbot, 4 JS pitch, 2 JS META) ; cache-busters des 13 JS montés.

# LOT 1.6.079 — Flux interrompu, fuite du bloc SQL, error_detail (Release 1.6.079, 01/12/2026 ;
# audit P1 du 30/11, décisions D1-D11). Aucun prompt, aucun .po.
# A (D1-D5) : interruption Gemini APRÈS émission (429, autre erreur API, délai inter-morceaux) signalée par
# stream_gemini_chat (failure_box["truncated"]), jamais comptée comme un succès (_record_failure). Mode strict :
# texte tronqué jeté, 1 relance complète (disjoncteur fermé, < 10 s depuis la 1re tentative, 2 s + U(0,1 s),
# sans relance V143), sinon repli de saturation. Mode normal : événement final « interrupted ». error_detail
# StreamVertex429 / StreamTimeout / StreamVertexError, is_error=1. Journal « — fallback » seulement si repli
# envoyé, sinon « — truncated ».
# B (D6) : front (7 fichiers chatbot) : réponse « interrupted » non poussée dans l'historique ; cache-busters
# hybride-chatbot.js v=4.6, hybride-chatbot-em(-es/-pt/-de/-nl).js v=1.5, hybride-chatbot-em-en.js v=1.4.
# C (D7-D8) : filtres de sortie : [RÉSULTAT SQL…] avec suffixe (forme longue, INDISPONIBLE) + balises de
# contexte envoyées à Gemini ; lignes internes du bloc SQL (« clé: nombre | … », consigne V111, compteur)
# retirées entières (StreamBuffer : rétention de ligne, abandon sur troncature) ; flux == texte entier.
# D (D10-D11) : error_detail TagLeak (fuite filtrée) ; sql_status ERROR → SqlExecError / SqlGenError /
# SqlRoUnavailable / SqlTimeout / SqlError (SqlVertex429 inchangé). Préséance dans log_from_meta.
# Bump requis : ETag HTML lié à APP_VERSION.

# LOT 1.6.078 — Troncature anti-réintro en flux, relance 429 SQL, ordinaux (Release 1.6.078, 26/11/2026 ; audit P1
# du 24/11, décisions D1-D10). Aucun prompt, aucun .po, aucun cache-buster.
# A (D1-D3) : l'anti-réintro F14 n'est plus appliqué par morceau dans StreamBuffer (le `^` du motif valait au
# début de chaque morceau : phrases tronquées ou effacées) mais par début de ligne réel, sur le texte sans tags /
# CF-7 / CJK, puis compaction (ordre de _clean_response) ; rétention seulement si la ligne peut commencer par un
# des 7 verbes, plafond 200 caractères (libération sans anti-réintro). Flux == _clean_response(texte entier),
# modes normal et strict ; motif _REINTRO_RE et signature de _clean_response inchangés.
# B (D4-D6) : génération SQL Loto + EM : 1 relance sur 429 seulement (2 s + U(0,1 s), tentative min(8 s, restant
# − 0,5 s), pas de relance si restant < 3 s) dans le plafond existant de 10 s ; un seul échec au disjoncteur sql ;
# chat_log.error_detail = "SqlVertex429" si l'échec final est un 429 (is_error inchangé).
# C (D7-D9) : ordinaux du rang par langue sur /em/statistiques et /em/paires (fr 1er, en 1st/2nd/3rd/th, es 1.º,
# pt 1.ª, de 1., nl 1e), « 1er » sur les 2 pages Loto, toLocaleString avec la locale de la page.
# Bump requis : ETag HTML lié à APP_VERSION.

# LOT 1.6.077 — traffic_source, compteurs admin, export CSV technique (Release 1.6.077, 23/11/2026 ; audit RO
# chat_log du 23/11, option A). Aucune modification des réponses du chatbot (routage, détecteurs, garde-fous,
# filtres de sortie, prompts inchangés). ip_hash / session_hash de chat_log ne seront jamais remplis (promesse
# de confidentialité 1.6.072, textes inchangés).
# A : migration 029 (028 réservé au lot ip_ban) — chat_log.traffic_source VARCHAR(8) NOT NULL DEFAULT 'public'.
# B : utils.classify_traffic_source(request) : X-LotoIA-Smoke = 1 → test, IP owner (is_owner_ip) → owner, sinon
# public ; les 3 routes chat ne passent que l'étiquette ; rangée dans _chat_meta (_meta() et ctx) → log_from_meta
# → log_chat_exchange (valeur hors liste → public).
# C : admin Chatbot Monitor : KPI « Visiteurs uniques » (session_hash vide → 1) remplacé par « Échanges publics » ;
# calendrier : chat_log retiré de l'UNION visiteurs ; cache-buster admin.js v=23 → 24.
# D : export CSV technique (15 colonnes, sans question / response_preview / ip_hash / session_hash), from / to,
# filtre traffic_source, 400 sur paramètre invalide. Bump requis : ETag HTML lié à APP_VERSION.

# LOT 1.6.076 — Presse : textes du chatbot (Release 1.6.076, 22/11/2026 ; inventaire RO du 22/11). Lot de textes :
# aucun routage, détecteur, garde-fou ni filtre de sortie touché ; balises internes des prompts inchangées.
# T1 : bloc « IA Grounded » des 7 prompts chatbot → bloc « ancrage sur la base des tirages » (serveur récupère, modèle
# rédige ; « grounded » cité une fois entre guillemets ; « temps réel » proscrit pour se décrire).
# T2 : FAQ des prompts « Comment HYBRIDE obtient-il ses données ? » (option A : l'IA générative peut se tromper).
# T3 : repli « Je n'ai pas ces données en temps réel » → « Je n'ai pas cette statistique sous la main » (6 langues).
# T4 : « statistiques LIVE » → « statistiques à jour » (Loto + EM 6 langues ; PT « EM DIRETO »).
# T5 : prompt Loto « depuis 2019 » → « des 7 dernières années » (fenêtre glissante).
# T6 : prompt Loto, FAQ source des données : « Base mise à jour depuis novembre 2019 » → 7 dernières années.
# T7 : prompt Loto, FAQ « année 2019 » : début 6/11/2019 et « 24 tirages » retirés, fenêtre glissante expliquée.
# T8 : prompt Loto, simulateur « tous les tirages de la base (7 dernières années) ».
# T9 : exemple « est ce soir ! » → « a lieu [jour] [date] » + « ce soir » seulement si le bloc l'indique.
# T10 : réponses toutes faites (insultes L1, Loto + EM 6 langues) sans « seul chatbot … en temps réel ».
# T11 : hero EN /en/euromillions/hybride « grounded in real data » → « based on real data ».
# T12 : launcher meta / og / twitter « statistiques en temps réel » → « mises à jour après chaque tirage » (+ 6 .po).
# R-9 : widgets chatbot EM ES/PT/DE/NL : aria-label Close / Send → clés chatbot_close_label / chatbot_send_label
# (motif du widget FR), cache-busters ?v=1.3 → 1.4. Bump requis : ETag HTML lié à APP_VERSION.

# LOT 1.6.075 — Audit journaliste (Release 1.6.075, 21/11/2026). A : FAQ /hybride Loto + EM « HYBRIDE peut-il me
# donner des numéros gagnants ? » (grilles générées ≠ pronostics, score /100 ≠ probabilité de gain), HTML = JSON-LD.
# B : news Loto + EM, chiffres datés « 729 / 981 tirages (à cette date) » remplacés par « l'historique officiel des
# tirages » (8 occurrences), mention « Article mis à jour le 21 novembre 2026. » sur l'article « EuroMillions arrive
# sur LotoIA », dateModified 2026-11-21 des articles modifiés présents dans le JSON-LD, LAST_NEWS_DATE 2026-11-21.
# C : pied de page app-version v1.5.004 → v1.6.075 en dur (pages Loto statiques + em/_footer.html, garde de test),
# « 1.001 » → « 1.5.0 » (news Loto + EM), CTA news « … moteur HYBRIDE de LotoIA. » (sans version).
# E : « depuis novembre 2019 » → « sur les 7 dernières années » (pages servies + .po).
# F : « Grounded », « grounding » et « (en) temps réel » qualifiant le chatbot retirés des pages servies (FAQ, À
# propos, HYBRIDE, loto-ia / euromillions-ia, accroches chatbot Loto + EM, news du 15/03, launcher ; JSON-LD et
# meta compris ; classes CSS .grounded-* conservées) ; phrases à sujet explicite « Les réponses de … sont ancrées
# sur la base officielle des tirages, mise à jour après chaque tirage ». RAG : « le serveur récupère … puis le
# modèle rédige … ». /hybride : « ne donne PAS de "numéros magiques" : les grilles qu'il génère ne sont pas des
# pronostics ». Sitemap : _EDITORIAL_LASTMOD 2026-11-21 des pages modifiées. Aucun prompt, aucun Python de
# pipeline, aucun JS/CSS, aucun cache-buster. Bump requis : ETag HTML lié à APP_VERSION.

# LOT 1.6.074 — Fix chatbot : étoiles, numéros et prochain tirage hors FR (Release 1.6.074, 19/11/2026 ; audit RO
# 074 du 19/11). CF-1 contrôle 2 : une étoile à deux chiffres n'est plus coupée (« étoile 12 » ≠ {1, 2}), paire lue
# après la suite citée ; CF-4 Phase 1 EM hors FR : « number / número / Nummer / Zahl / nummer N » (lang ≠ fr seulement) ;
# CF-5 Phase 0-bis EM dans les 6 langues + formes fléchies de _NEXT_KW_RE (sans « prochaine ») ; CF-7 filtre de
# sortie : noms de blocs traduits des prompts EM + lignes « Datum / Dag / Tijd… » en tête ; CF-3 « top N des
# paires / triplets » en Phase P. Aucun prompt, aucune chaîne d'interface, aucun cache-buster. Bump requis : ETag
# HTML lié à APP_VERSION.
# D3 : tri déterministe des paires, paires d'étoiles et triplets (compte puis numéros) ; Phase P : ex aequo du 5e
# rang transmis à Gemini (plafond 10, rang de compétition, mention ex aequo).

# LOT 1.6.073 — Fix chatbot : routage des questions sur un numéro (Release 1.6.073, 18/11/2026 ; audit étoiles /
# numéros du 18/11). Garde « question sur un numéro » (chat_pipeline_shared._number_question_guard) : la Phase 0-bis
# (sans mot « prochain ») et la Phase T `latest` cèdent la main à la Phase 1 ou à la Phase SQL (CE-1, CE-2) ;
# libellé « Date du dernier tirage enregistré (… ce n'est PAS la dernière sortie d'un numéro) » dans le bloc
# [PROCHAIN TIRAGE] Loto + EM ; règle « numéro sans données » dans les 7 prompts chatbot (CE-6). Aucun CSS / JS,
# aucun cache-buster. Bump requis : ETag HTML lié à APP_VERSION.

# LOT 1.6.072 — Conformité RGPD / CNIL et transparence IA (Release 1.6.072, 16/11/2026). GA4 en Consent Mode de
# base (gtag créé seulement après accord, purge des cookies _ga au retrait, file d'attente des événements) ;
# bandeau et page cookies réécrits (6 langues), version du consentement 2.0 (tout choix antérieur redemandé) ;
# politique de confidentialité Loto + EM 6 langues réécrite (données réelles, durées, prestataires, CNIL) ; mentions
# légales (hébergeur, Vertex AI, article 50 de l'AI Act, adresse unique contact@) ; pages Avertissements (ligne AI
# Act) ; FAQ /hybride et /faq, À propos, accroche /fr et prompts du chatbot alignés (D4, D8, Q/R données) ;
# /hybride EM et page Numéros sans « automatique ». Mode nuit /hybride Loto + EM : questions d'exemple ambre, CTA
# bleu, boutons du CTA EM corrigés dans les 2 thèmes ; liens --legal-link-color ambre en nuit.
# Cache-busters cookie-consent.js ?v=7→8, analytics.js ?v=4→5, style.css ?v=15→16. Bump requis : ETag HTML lié à
# APP_VERSION.

# LOT 1.6.071 — Papier news « Merci » (Release 1.6.071, 14/11/2026). Nouvel article en tête de /news (FR en dur)
# et des 6 pages news EM (gettext, 18 msgid neufs × 6 .po + .pot, à la main) : 3 chiffres d'audience datés et
# sourcés (Google Search Console, Umami, avis du site), confort de lecture (1.6.069 A2/A1/B8a + 1.6.063), phrase
# « ce que LotoIA est » reprise mot pour mot du papier du 10/06 (msgstr copiés), lien contact = modale existante.
# Classe featured déplacée du 10/06 vers le nouvel article ; NewsArticle en tête des @graph. LAST_NEWS_DATE
# 2026-11-14. Aucun CSS, JS, cache-buster ?v=, meta/og/twitter ni hreflang touché. Bump requis : ETag HTML lié
# à APP_VERSION.

# LOT 1.6.070 — BOT_IPS (Release 1.6.070, 12/11/2026). Fichiers ipranges de Google déplacés (301 depuis le
# 08/07/2026, client httpx sans suivi des redirections → partie Google dynamique de la liste blanche vide, 4
# WARNING par worker à chaque rafraîchissement) : googlebot → /static/crawling/ipranges/common-crawlers.json,
# google_special → /static/crawling/ipranges/special-crawlers.json ; google_user_triggered(2) retirées des
# sources et d'expected_sources (7 sources, non réactivées). Échec d'une source de la liste blanche journalisé
# en ERROR (liste noire inchangée, WARNING). Aucun cache-buster ?v= ni gabarit touché. Bump requis : ETag HTML
# lié à APP_VERSION.

# LOT 1.6.069 — Site propre avant la salve presse (Release 1.6.069, 11/11/2026). A1 : modale EM (générateur +
# simulateur), box-shadow de .sponsor-popup-modal ramené à 3 couches (10 copies dorées décalées supprimées),
# sponsor-popup-em.css ?v=14→15. A2 : FAQ /loto/statistiques lisible en nuit (summary → --theme-text-primary)
# + « depuis novembre 2019 » (repli JSON-LD 2019-11-06 inchangé, 1.6.070). B4 min. : version-inject.js sur
# /historique. B6 : pastille de profondeur du générateur EM dégagée de la mascotte (padding-right ≥ 769 px).
# B8a : titre des résultats lisible en nuit (Loto + EM, inline). B9 : titre de la console de la modale Loto en
# blanc (sponsor-popup.css ?v=14→15). P : /api/pitch-grilles, sortie « cap total 14s » → 503 + échec compté
# au disjoncteur (aligné sur la sortie sœur ; était 500). Bump requis : ETag HTML lié à APP_VERSION.

# LOT 1.6.068 — Libellés IA / génération sur /accueil (Release 1.6.068, 10/11/2026). Aucun cache-buster ?v=
# touché (1 seul fichier de contenu : ui/accueil.html, page FR statique sans i18n). Puce « Génération de
# grilles par IA » → « Exploration de grilles statistiquement équilibrées » ; encart EuroMillions « générateur
# IA » → « exploration de grilles » ; coquille de la carte Analyse « équilibre, équilibre » → « équilibre »
# (« conformité » NON restaurée, retrait délibéré du 13/02 6cb7f5c) ; og:description + twitter:description
# variante B (« modélisation IA » retiré). <title>, meta description et JSON-LD inchangés (golden T9). Bump
# requis : ETag HTML lié à APP_VERSION. Titre du générateur EM « … IA » hors lot.

# LOT 1.6.067 — Vérité HYBRIDE + coûts de la console (Release 1.6.067, 09/11/2026). Aucun cache-buster ?v=
# touché (HTML, templates, .po, prompts, Python ; JS admin inline). A : pondération décrite qualitativement
# partout (3 fenêtres 5 ans / 2 ans / historique disponible, tirages récents plus lourds), aucun pourcentage
# public ; /moteur (Loto + EM) : modes = texte de la FAQ ; news archivées corrigées + note « Mise à jour du
# 09/11/2026 », compteurs datés « (à cette date) », meta EM « plus de 700 » ; « zéro hallucination » retiré
# des pages, des msgid et des 7 prompts actifs (consigne « zéro invention » conservée) ; note JSON-LD
# /euromillions = toutes les sources EM (services/em_rating.py) ; 33 msgid EM, msgstr hors FR traduits au
# prompt n° 2 ; LAST_NEWS_DATE 2026-11-09 (pages news modifiées). B : COST_CONFIG recalibré (facture
# octobre 2026) et surchargé par admin_config cost_* (/admin/config), Cloud Run en forfait, poste « autres »,
# seuils coût mensuel 165/200 (attendu × 1,15 / × 1,40) lus par la carte, 4 appels Vertex tracés
# (chat_*_sync, pitch_*, sql_*), latence moyenne Gemini sur chat_* seulement. « depuis novembre 2019 »
# inchangé (lot dédié avant le 28/11).

# LOT 1.6.066 — Formats de date : JJ/MM/AAAA pour toute date numérique affichée (Release 1.6.066,
# 05/11/2026). Cache-busters ?v= touchés : admin.js v=23, simulateur.js v=8, app.js v=14,
# simulateur-em.js v=9 et app-em.js v=11 (défauts config/templates.py ET surcharges FR de
# routes/em_pages.py alignés). Nouveau module services/date_format.py (format_date_num /
# format_datetime_num, aucune conversion de fuseau ; ≠ base_chat_utils._format_date_fr, texte chatbot)
# + filtres Jinja date_num / datetime_num. Admin : factures / contrats (liste + détail), Impressions /
# Engagement (tableaux + graphiques), titre de la modale Performance, Monitoring 7 j / 30 j « 04/11 06h »
# (était MM-JJ HH) + timeline des bots ; PDF sponsor (jour + période perso), realtime, cockpit ; e-mail
# d'alerte « JJ/MM/AAAA HH:MM:SS UTC ». Public : « Dernière sortie » des statistiques EM, infobulles des
# simulateurs Loto + EM, fenêtres méta du générateur EM (6 langues, plus de toLocale*), PDF méta Loto + EM
# (formaté au point d'appel ; _fetch_last_draw_date_* restent ISO pour le sitemap). H1 : getNextDrawDate
# (app.js, app-em.js) en date locale (plus de veille entre 0 h et 1-2 h). en.po : 16 msgstr (dates
# britanniques, heures 24 h, 9 exemples /en/euromillions/hybride traduits). Chatbot, CSV, tables de
# locale inchangés.

# LOT 1.6.059 — Lot redirection + correctif formule du chatbot (Release 1.6.059, 24/10/2026). Aucun
# cache-buster ?v= touché (aucun JS/CSS/template modifié).
# Redirection : GET / et les 11 redirections legacy de main.py conservent la query string (UTM) ;
# repli de / en FR si Accept-Language absent ou vide, EN s'il est présent sans langue supportée ;
# x-default du launcher → /fr via LAUNCHER_X_DEFAULT_URL (page + sitemap) ; 302 de / en
# Cache-Control private, no-cache + Vary: Accept-Language. /accueil, /loto, /euromillions/generateur
# inchangés (golden T9). Chatbot : les 7 prompts chargés (Loto FR + EM × 6) ne donnent plus aucune
# formule, aucun poids ni pourcentage de pondération ; texte qualitatif figé à la place.

# LOT 1.6.058 — Lot B étape 2 : bascule de l'IP client (Release 1.6.058, 22/10/2026). Aucun
# cache-buster ?v= touché (aucun JS/CSS/template modifié).
# utils.get_client_ip / get_client_ip_from_scope : entrée de X-Forwarded-For ajoutée par le Google Front
# End, hops[-_GOOGLE_XFF_HOPS] avec _GOOGLE_XFF_HOPS = 1 (constante du code, mesurée en 1.6.057 :
# staging 20/10 et prod 21/10, identique sur lotoia.fr et run.app), toutes les lignes XFF jointes dans
# l'ordre, normalisée par ipaddress ; CF-Connecting-IP et X-Origin-Auth jamais lus. XFF absent → pair
# TCP (dev local, TestClient) ; XFF inexploitable → "" + log [CLIENT_IP] xff_unusable sans IP (plafond
# 50 par processus). Diagnostic CLIENT_IP_DIAG conservé, désactivé par défaut (CLIENT_IP_DIAG=1).

# LOT 1.6.057 — Lot B étape 1 : diagnostic CLIENT_IP_DIAG, AUCUN changement de comportement (Release
# 1.6.057, 21/10/2026). Aucun cache-buster ?v= touché (aucun JS/CSS/template modifié).
# Faille (19/10) : get_client_ip / get_client_ip_from_scope prennent XFF[0], falsifiable (admin, owner,
# rate limit, ip_ban, BOT_IPS, access log). Infra : Cloudflare DNS seul + domain mapping Cloud Run.
# 1.6.057 mesure le nombre d'entrées XFF ajoutées par Google (_GOOGLE_XFF_HOPS, figé en 1.6.058) :
# utils.log_client_ip_diag appelé une fois par requête dans AccessLogMiddleware, ligne [CLIENT_IP_DIAG]
# sans IP ni valeur d'en-tête (host, probe, xff_lines, xff_len, hop_kinds, cand_n1/n2,
# same_as_current_n1/n2, peer). Actif par défaut, CLIENT_IP_DIAG=0 le coupe ; plafond 80 + 20 par
# processus, soit 200 par instance ; quota de 20 réservé aux mesures /api/version?cidiag=1 (le marqueur
# ne choisit que le quota). get_client_ip inchangée (XFF[0]).

# LOT 1.6.056 — P0-1 anti-hallucination : faux positifs du contrôle 2 en Phase 2 (Release 1.6.056,
# 20/10/2026). Aucun cache-buster ?v= touché (aucun JS/CSS/template modifié).
# Cause : V141 A.4 Fix 2 a rendu [ANALYSE DE GRILLE] factuel → la garde Fix 1 ne saute plus la
# Phase 2 ; le contrôle 2 croisait 1re suite (grille soumise) × 1re date (meilleure correspondance
# du bloc) → 29/41 analyses de grille bloquées sur 30 j (cas chat_log 8011), 29/29 faux positifs.
# Correctif (chat_pipeline_gemini.py, Phase 2 seulement) : appariement date ↔ suite par ligne
# (_pair_phase2_draw_citations / _find_draw_dates) ; grille soumise écartée seulement si la date
# figure dans le bloc d'analyse (log-only PHASE2_GRID_PAIR_SKIPPED : risque accepté, mesurable ;
# log-only PHASE2_DATE_UNPAIRED : dates de Phase 2 non appariées, mesure de couverture) ;
# _verify_cited_draw extrait tel quel (logs PHASE0_* inchangés). Phases 0/1/T/3/3-bis inchangées.

# LOT 1.6.055 — robustesse chatbot + défense SQL (Release 1.6.055, 17/10/2026). Aucun cache-buster
# ?v= touché (aucun JS/CSS/template modifié). Correctifs :
# 0. Routes admin calendrier (admin_calendar.py, admin_perf_calendar.py) sur get_connection() :
#    le compte lecture seule chatbot_ro n'a SELECT que sur tirages / tirages_euromillions.
# 1. Garde-fou pytest (tests/conftest.py) : tout appel réel Vertex (google.genai.Client) ou DB
#    (aiomysql.create_pool/connect) fait échouer le test, même si l'exception est avalée.
# 2. Flux SSE : StreamBuffer ne perd plus les \n en bord de morceau (strip unique de la réponse,
#    pas de collage « Jene ») ; _format_date_fr accepte date/datetime/« AAAA-MM-JJ HH:MM:SS ».
# 3. Défense SQL fail-closed : extraction complète des tables (virgules, JOIN, parenthèses,
#    schema.table, instruction TABLE rejetés) ; SQL généré exécuté via get_connection_chatbot_sql()
#    (pool lecture seule ou rien, jamais de repli sur le pool principal) → statut ERROR +
#    log RO_UNAVAILABLE + message 6 langues. get_connection_readonly() inchangé.
# 4. EuroMillions tolérant (_EM_NAME : fautes + 6 langues) aligné détection / own game / cross-sell ;
#    prompt Loto : EuroMillions jamais refusé, orienté vers /euromillions.
# 5. Exemple « Marco » supprimé des 3 prompts FR (+ test anti-prénom sur prompts/**/*.txt).
# 6. Tokens Gemini de la réponse finale jusqu'à chat_log (gemini_tokens_in/out ; pas la génération SQL).
# 7. Encadré sponsor du chat derrière CHAT_SPONSOR_INLINE (défaut OFF) : sponsor-inline-shown et
#    GA4 *_chat_sponsor_view tombent à 0 ; popups/encadrés des pages et PDF non concernés.

# LOT GA4 — sessions orphelines « Unassigned » (Release 1.6.054, 14/10/2026). RUPTURE DE SÉRIE GA4
# (annotation GA4 le jour du déploiement). Cause principale : session_end_lotoia émis sur
# visibilitychange / beforeunload sans contrôle d'ancienneté → onglet repris > 30 min puis masqué =
# session sans page_view ni source. Correctifs, tous dans ce lot (ui/static/analytics.js sauf G/H) :
# A. session_end_lotoia + setupSessionTracking supprimés ; LotoIAAnalytics.ux.sessionEnd = no-op
#    (compat API publique) ; vidage pagehide/beforeunload du tampon lotoia_* conservé.
# B. Marqueur d'appareil owner : au 1er passage avec window.__OWNER__, localStorage
#    lotoia_internal = « 1 » → ensuite GA4 n'est JAMAIS chargé sur cet appareil (pas de script, pas
#    de dataLayer, aucun hit), quel que soit le réseau. Marqueur PERMANENT sur l'appareil ; pour le
#    retirer : console du navigateur → localStorage.removeItem('lotoia_internal'). Umami inchangé
#    (umamiBeforeSend ne lit que __OWNER__ / __IS_AI_BOT__ — filtrage Umami = lot séparé).
# C. Consent default lu depuis le choix stocké (lotoia_cookie_consent, expiration 13 mois respectée,
#    aussi dans le fallback de hasAnalyticsConsent) ; acceptation en cours de page = 1 seul page_view.
# D. File d'attente sendGA4Event + tampon produit tant que baselineReady est faux (config + page_view
#    pas encore partis), vidés dans l'ordre après le page_view ; gtag bloqué → vidés sans envoi.
# E. Vidage du tampon produit : events > 30 min jetés (timeout de session GA4).
# F. pageshow persisted (retour bfcache) + consentement + gtag chargé + pas owner → 1 page_view.
# G. rating-popup.js : bandeau + rating_popup_shown différés au retour en visible.
# H. sponsor-popup*.js : sponsorImpression seulement page visible ; écran résultat META 75
#    (sponsor-result-shown / sponsor-pdf-mention → /api/sponsor/track) compté au retour en visible.
# I. Cache-busters : analytics.js v=4, rating-popup.js v=10, sponsor-popup.js v=11,
#    sponsor-popup75.js v=19, em/sponsor-popup-em.js v=11, sponsor-popup75-em.js v=14 (pages
#    servies ; legacy ui/em, ui/en/euromillions, ui/index.html en 301 non touchés).
#
# Cycle 2A SEO lot (b) — /loto/numeros-les-plus-sortis rendu serveur (Release 1.6.053).
# Les 25 lignes codées en dur (top 10 / flop 10 / Chance) étaient FAUSSES : créées le 22/02
# (132ae4c) avec mention [À VÉRIFIER], mention retirée le 06/03 (c7e6c97) sans vérification ;
# chiffres repris par Copilot. Structure HTML strictement intacte (squelette DOM identique) :
# seules les valeurs deviennent des marqueurs __NPS_*__ rendus par services/loto_top_numbers.py.
# Boules = get_frequency_snapshot (source unique 1B, même tri / départage) ; Chance =
# get_secondary_snapshot (tirages au Chance NULL exclus, fenêtre d'import V135 → `pending` dans
# la clé de cache et l'ETag). Égalité à la dernière place = texte dans le <p> existant.
# dateModified = dernier tirage. Fallback : dernier snapshot valide (< 7 j) sinon « — ».
# ETag / Last-Modified / 304 par la route (main._DATA_DATED_ROUTES).
#
# Cycle 2A SEO Phase 1B — chiffres clés rendus serveur sur /loto/statistiques (Release 1.6.052).
# Bloc « Statistiques du Loto : les chiffres clés » (intro dynamique, top 5 / flop 5, total,
# période first_draw→last_draw, mention d'égalité à la 5e place) + JSON-LD Dataset dateModified
# (= dernier tirage, jamais now()) et temporalCoverage dynamiques. Source unique :
# BaseStatsService.get_frequency_snapshot, partagée avec /api/stats/top-flop (Loto) — cache
# indexé sur (first_draw, last_draw, total) → invalidation naturelle après chaque tirage, sans
# hook post-import. Fallback DB/cache/timeout → page 200 sans bloc. ETag / Last-Modified / 304
# gérés par la route (main._DATA_DATED_ROUTES, condition sur le CHEMIN : FileResponse intactes).
#
# Cycle 2A SEO Phase 1A — cluster « statistiques loto » (Release 1.6.051, 05/10/2026).
# /loto/statistiques : title/H1/meta re-ciblés « statistiques loto » + FAQ éditoriale 4 <details>
# (texte statique, pas de JSON-LD FAQPage). /accueil : H1 + corps allégés, title/meta/JSON-LD
# strictement inchangés. Maillage : ancre footer « Statistiques » → « Statistiques Loto » (18 pages).
# Bump nécessaire : ETag HTML = md5(APP_VERSION:path) → sans bump, 304 sur l'ancien HTML.
#
# Chantier A — Chiffres périmés + contre-vérités de dates (Release 1.6.050, 03/10/2026).
# Compteurs de tirages codés en dur (986/967/981/729/730/979/980/982/990/1800) remplacés par
# des formulations arrondies non-périssables (« plus de 1 000 » Loto, « plus de 700 » EM) sur
# pages HTML, templates EM, réponses chatbot, prompts Gemini et .po 6 langues. Contre-vérités
# de dates corrigées (« depuis 1976 », « depuis 2004 », « plus de 20 ans » → « depuis novembre
# 2019 » Loto, « sur les 7 dernières années » EM) ; date de début Loto 4 → 6 novembre 2019.
# Curseurs du générateur (Loto + EM) : fenêtres d'analyse en chargement 100% API, fin des
# valeurs de secours périmées ("---" tant que l'API n'a pas répondu). Cache-busters JS bumpés.
#
# V143 — Retry 429 chat streaming + observabilité 429 + timeout 1er-token (Release 1.6.049,
# 11/06/2026). Diagnostic 3 audits READ-ONLY 11/06 : NoChunks 52%/24h chatbot = 429
# RESOURCE_EXHAUSTED du Dynamic Shared Quota régional Vertex (gemini-2.5-flash europe-west1 :
# AUCUN quota RPM par projet — vérifié API Service Usage —, capacité partagée régionale,
# dégradation externe 08→11/06 : taux 0,6%→31% pendant que le volume baisse, couche Vertex
# intouchée depuis V142.F-bis 26/05, 1er 429 du retour sur révision 00880 SANS rebuild →
# cause Google, pas le code). Fix 3 volets : (#2) retry 429 pattern V129.1 porté à
# stream_gemini_chat (services/gemini.py) — opt-in kwarg max_retries (défaut 0, chat passe 2
# via _STREAM_MAX_RETRIES_429 + identity gate `_stream is stream_gemini_chat`), backoff
# 2·2^n + jitter [0,1s], cap 12s calibré chat (≠14s pitch, borné start-timeout 10s), garde
# anti-double-émission SSE _yielded_any (retry interdit après le 1er chunk émis), check
# breaker OPEN per-itération, max 1 _record_failure/requête (retries silencieux). (#3) corps
# de l'exception loggé sur les 5 handlers 429 (gemini.py + gemini_shared.py + pitch
# chat_pipeline_gemini.py + chat_sql.py + chat_sql_em.py) + error_detail différencié
# Vertex429 / InterChunkTimeout / VertexError / NoChunks via out-param failure_box (additif
# strict, sémantique exceptions/breaker inchangée). (#5) timeout 1er-token 15s distinct de
# l'inter-chunk 8s V131.F (8 cas/24h slow-start DSQ tués à tort). Hors scope acté : bug
# breaker #4 (timeout→record_success, gemini.py), endpoint global (tradeoff ANJ/RGPD),
# retry SQL/enrichment (lot ultérieur si dégradation DSQ persiste).
#
# Lot SEO #5 — lastmod sitemap par catégorie (Release 1.6.048, 11/06/2026).
# Finding 🟠 #5 audit SEO on-page 10/06 : <lastmod> identique (= LAST_DEPLOY_DATE =
# date.today() à l'import) pour les ~98 URLs → signal de fraîcheur ignoré par Google.
# Fix routes/sitemap.py : lastmod par catégorie — pages dynamiques Loto (7) = date du
# dernier tirage Loto (réutilise routes/api_pdf.py::_fetch_last_draw_date_loto), pages
# dynamiques EM (~36, 6 langues) = date du dernier tirage EM (routes/em_analyse.py::
# _fetch_last_draw_date_em), pages news FR+EM (7) = LAST_NEWS_DATE (nouvelle constante
# ci-dessous, bump MANUEL à chaque article), pages éditoriales + launcher (~48) = dict
# _EDITORIAL_LASTMOD (routes/sitemap.py, dates git harmonisées — décision Jyppy 11/06 :
# git = dernière modif réelle du fichier, pas le JSON-LD obsolète —, bump MANUEL quand
# un lot touche une page). Robustesse : les 2 fetchs ne lèvent jamais (try/except →
# None interne) → fallback LAST_DEPLOY_DATE, le sitemap répond toujours 200 même DB
# down. Structure URLs/hreflang/priorités/dédup inchangée. Hors scope (backlog) :
# header HTTP Last-Modified HTML (main.py), placeholder __DATE_MODIFIED__ JSON-LD
# (pages.py), dérive date.today() à l'import / DEPLOY_DATE au build (lot infra).
#
# News transparence + lexique PDF public (Release 1.6.046, 10/06/2026).
# Article « LotoIA renforce sa transparence : nouveaux outils d'analyse et lexique pédagogique »
# publié en tête de ui/news.html : article HTML featured (le 1.6.020 redevient news-post simple)
# + bloc JSON-LD NewsArticle (datePublished 2026-06-10) en tête du @graph. Wording ANJ-safe
# strict (analyse/transparence/pédagogie, zéro chiffre, zéro numéro, zéro promesse de gain),
# encadré jeu responsable aligné mot à mot sur le footer (09 74 75 13 13 + interdiction mineurs
# + lien Joueurs Info Service). Lexique : COPIE docs/LEXIQUE_LOTOIA.pdf (gitignored) →
# ui/static/lexique-lotoia-fr.pdf (tracké git, servi /ui/static/, convention -fr scalable i18n
# future -en/-es/...), lié depuis l'article. Volet EM reporté post-traduction 6 langues (règle
# ZERO FR string visible). Aucun changement Python runtime, sitemap inchangé (/news déjà
# indexé weekly), title/meta de page inchangés.
#
# Panneau Empreinte de génération HYBRIDE — cockpit ÉCRAN admin (Release 1.6.045, 09/06/2026).
# Nouvel étage read-only « Empreinte de génération HYBRIDE » dans /admin/cockpit : lit la clé
# engine_explainability du JSON de run OOS (palier 1, produite hors-ligne par tools/, commit
# a032ef0) et l'affiche à l'ÉCRAN admin owner-only. (A) bar chart Chart.js déviation intra-zone
# par numéro, coloré par zone ; (B) table numéros les plus générés (numéro|fréquence|déviation
# globale|déviation intra-zone|zone) ; (C) mini-table secondaire fusionnée (numéro|fréquence|
# déviation, plage complète) ; (D) notes d'honnêteté (sélection stochastique, decay off, agrégat
# contextes) ; encadré « Lecture rapide » généré côté parser, STRUCTUREL et ZÉRO CHIFFRE (zones
# en positions bas/centre/haut, leviers en niveaux faible/modéré/fort) — garde-fou ANJ : aucun
# numéro lisible comme un pick. CONFINEMENT PDF : la clé entre dans le view-model partagé mais
# cockpit_pdf_generator.py ne la rend JAMAIS (liste blanche de clés explicite, comme diff déjà
# présent et non rendu) → explicabilité ÉCRAN uniquement, PDF inchangé. MUR ÉTANCHE intact :
# services/cockpit_parser.py n'importe aucun tools.* (scan AST test_cockpit_wall.py reste vert).
# 2 fichiers principaux (services/cockpit_parser.py + ui/templates/admin/cockpit.html) +
# tests/test_explainability_cockpit_parser.py (nouveau). routes/admin_cockpit.py passe-plat
# inchangé, cockpit_pdf_generator.py inchangé. Pas de cache-buster (JS inline dans le template).
#
# Export PDF cockpit + lien nav (Release 1.6.044, 08/06/2026) — lot UI.
# (a) Bouton « Exporter en PDF » sur /admin/cockpit : re-POST du JSON brut → POST /admin/cockpit/pdf
# (owner-only, gardes 25 Mo dupliquées de /analyze qui reste byte-identique) → normalize_run →
# services/cockpit_pdf_generator.py::generate_cockpit_pdf (Platypus A4, FR-only). PDF diffusion-grade :
# 4 étages (signature triée JSD / conformité Tier 1 / histogramme stratification 3 séries matplotlib
# Agg → io.BytesIO SANS temp file disque → platypus.Image / secondaire), framing neutre strict,
# disclaimer ANJ de repli TOUJOURS en pied + disclaimer secondaire verbatim si présent, limitations
# du run affichées. Run dégradé (error) → 400, jamais de PDF vide. Stateless/RAM, rien sur disque/DB.
# MUR ÉTANCHE : cockpit_pdf_generator ne consomme que le view-model, 0 import tools.* (scan AST
# test_cockpit_wall.py couvre services/**). (b) Lien « Cockpit » ajouté à la topnav admin (_base.html).
# Zéro nouvelle dépendance (matplotlib 3.9.2 + reportlab 4.1.0 déjà présents).
#
# Cockpit Métrique V_X.F (Release 1.6.043, 08/06/2026) — page admin read-only /admin/cockpit.
# Lit un JSON de run OOS V_X.F uploadé (drag-drop), le normalise en view-model stateless
# (services/cockpit_parser.py::normalize_run, pur, sans I/O, sans DB), affiche 4 étages
# (signature triée JSD / conformité Tier 1 / histogramme stratification 3 séries / secondaire +
# disclaimer ANJ verbatim). MUR ÉTANCHE : aucun fichier runtime (main/routes/services/engine/
# middleware/config) n'importe tools.* — test AST tests/test_cockpit_wall.py casse le build sinon.
# Aucune écriture disque/DB. Owner-only (OWNER_IP), noindex. Outillage tools/ inchangé.
#
# Fix CSP connect-src gateway.umami.is (Release 1.6.042, 07/06/2026) — Umami a basculé son
# endpoint de collecte POST /api/send sur gateway.umami.is ; notre connect-src ne whitelistait
# que cloud.umami.is + api-gateway.umami.dev (anciens) → collecte cassée silencieusement
# ~05/06 SANS push (falaise trafic jour record). Fix : ajout gateway.umami.is dans connect-src
# (main.py), anciens domaines conservés. Push GROUPÉ : ce bump embarque aussi les 5 commits R&D
# offline V_X.F (signature secondaire *_in_T1, plancher Monte Carlo + FDR, positionnelles
# secondaire, verdict effect_tier 3 niveaux, stratification dimension de signature) — outillage
# tools/ pur, AUCUN import depuis main.py/routes/services/engine (inertes pour le runtime web).
#
# Backtest fidélité + perf (Release 1.6.041, 04/06/2026) — behavior-preserving, rien de
# visible users (patch). T-1 hard-exclude relatif (anti future-leak recent_draws) + leviers
# runtime A+B sur le backtest signature statistique. Golden test bit-identique + smoke local
# vert + perf ~81x. Outillage offline tools/ (backtest_hybride.py, ab_futureleak.py,
# cmp_oos_vectors.py) + engine/hybride_base.py. Commit base 9ca87ce.
#
# Fix i18n numéros d'aide CHATBOT — complément 1.6.039 (Release 1.6.040, 02/06/2026).
# Le smoke staging 1.6.039 a révélé que le CHATBOT servait encore les ANCIENS organismes/
# numéros (PT « Linha Vida SOS Jogo 808 200 204 », NL « Gokkliniek 0800 35 777 »…) : 2 sources
# non couvertes par 1.6.039 (qui avait traité _GAMBLING_HELP, FAQ, footer/disclaimer .po, js_i18n).
# Source 6 — prompts Gemini chatbot EM `prompts/em/{en,es,pt,de,nl}/prompt_hybride_em.txt`
# (bloc [RESPONSIBLE GAMBLING] + FAQ « où trouver de l'aide », 2 lignes/langue, hard-codé,
# chargé brut par load_prompt_em → PAS lang-aware via dict). Source 7 — Phase A L3 (réponses
# DÉTERMINISTES avant Gemini, canal « j'ai besoin d'aide ») : `chat_detectors_em_guardrails.py`
# (ES/PT/DE/NL _ARGENT_L3_EM_*) + `chat_responses_em_en.py` (EN, retrait ncpgambling US non
# vérifié + ajout 0808 8020 133). FR (prompt + L3) déjà conforme, intact. Legacy EN aligné
# (prompts/chatbot/prompt_hybride_em_en.txt GambleAware→GamCare, mort-code runtime). Valeurs
# identiques au dict _GAMBLING_HELP. test_argent.py MAJ 6 assertions (begambleaware→gamcare,
# jugarbien→fejar, jogoresponsavel→sicad, bzga.de→check-dein-spiel.de, agog.nl→openovergokken).
# Approche : correction en dur (pas de centralisation prompts/L3 sur _GAMBLING_HELP = trop
# invasif pour hotfix → BACKLOG). 5779 tests passed. Re-smoke chatbot PT/NL à faire post-staging.
#
# Fix i18n numéros d'aide Jeu Responsable (Release 1.6.039, 01/06/2026) — hors sprint SEO.
# Bug pré-existant : le numéro/organisme d'aide au jeu était dupliqué et désynchronisé sur
# plusieurs sources (FAQ EM EN affichait le n° FR sous BeGambleAware ; PT/NL n° obsolètes).
# Numéros vérifiés double source officielle. Approche : (1) ROBUSTE — ajout de phone+phone_note
# à config/templates.py::_GAMBLING_HELP[lang] (numéro centralisé, fini le hard-code dans les
# msgid) + FAQ « Aide » (visible + JSON-LD) lit le dict ; (2) PRAGMATIQUE — correction des
# msgstr footer/disclaimer (.po) : EN url→gamcare, PT 808→1414 + Linha Vida + chamada gratuita,
# NL → Open Over Gokken 0800 24 000 22 ; (3) chatbot config/js_i18n.py org/url alignés (5 langs).
# Valeurs : FR Joueurs Info Service · EN GamCare/gamcare.org.uk/0808 8020 133 · ES FEJAR/fejar.org/
# 900 200 225 · PT Linha Vida (SICAD)/sicad.pt/1414 · DE BIÖG/check-dein-spiel.de/0800 1 372 700 ·
# NL Open Over Gokken/openovergokken.nl/0800 24 000 22. Vérif rendu 6 langues (FAQ+home+chatbot).
# BACKLOG : (1) templates légaux mentions-legales.html + disclaimer.html (annuaire multi-pays,
# audit contenu IE/BE/LU/AT/CH à valider) ; (2) centraliser js_i18n + légaux sur _GAMBLING_HELP.
#
# Sprint SEO P1c (Release 1.6.038, 01/06/2026) — FAQ EM étoffée (QW12, parité Loto ~30 Q).
# Source : docs/AUDIT_SEO_360_2026-05-30.md. FAQ EuroMillions (ui/templates/em/faq.html)
# passée de 13 (JSON-LD) / 15 (visible) désynchronisées à 33 Q cohérentes visible == JSON-LD.
# +16 nouvelles Q (équivalents Loto adaptés EM + longue traîne SEO : IA Grounded, IA prédire,
# moteur HYBRIDE 5+2, modes, indice convergence, combien tirages, chatbot, vs assistant
# généraliste, RGPD, site de jeu, en retard, numéros/étoiles les plus tirés, historique,
# multi-pays, écart) + fusion du doublon chaud/froid. Resync : 3 Q paires → visible (réutil.
# msgid), 5 Q visible-only → JSON-LD via striptags-reuse (zéro nouvelle traduction). 34 nouveaux
# msgid (17 Q + 17 R) traduits 6 langues (qualité éditoriale, style maison, wording ANJ strict :
# recadrage prédiction/site de jeu/en retard/numéros tirés, zéro promesse de gain). Édition .po
# ciblée par bloc + recompile 6 .mo. Rendu vérifié TestClient 6 langues (visible == JSON-LD == 33,
# zéro fuite FR). Aucun backend Python/JS.
#
# Sprint SEO P1b (Release 1.6.037, 01/06/2026) — Meta descriptions EM hors plage (QW3 volet EM).
# Source : docs/AUDIT_SEO_360_2026-05-30.md. Recalage des descriptions EM live (templates
# Jinja gettext) dans la plage SEO 120-160 codepoints. 5 pages hors-plage en FR (l'audit
# n'en citait que 3 : accueil 200, news 186, historique 105 ; détectés en plus : paires 180,
# hybride 184) → réécriture du msgid source + 6 traductions de qualité (FR/EN/ES/PT/DE/NL,
# style maison, zéro promesse de gain ANJ). + Tier2 statistiques EN (106→128, msgstr seul).
# 3 outliers DE marginaux (a-propos/euromillions-ia/simulateur >160) → backlog. Édition .po
# ciblée par bloc (diff propre, msgid/msgstr en ligne unique) + recompile 6 .mo. Rendu vérifié
# TestClient 36 cellules (6 pages × 6 langues) toutes ∈[120-160], zéro fuite FR. 18 fichiers
# (5 templates + 6 .po + 5 .mo + version). Aucun backend Python/JS.
#
# Sprint SEO P1a (Release 1.6.036, 01/06/2026) — Breadcrumb visible (QW4 + QW9).
# Source : docs/AUDIT_SEO_360_2026-05-30.md. Fil d'Ariane HTML visible aligné sur le
# BreadcrumbList JSON-LD existant. 12 pages Loto FR statiques (insertion <nav breadcrumb>
# après engine-nav + CSS inline avant </head>) + 12 templates EM Jinja (bloc {% block
# breadcrumb %} surchargeant em/_base.html, labels réutilisant les msgid gettext déjà
# traduits) + CSS inline dans em/_base.html. Style : barre couleur nav (sombre 2 thèmes).
# QW9 : pas de breadcrumb sur les 2 homes (Loto /accueil + EM home) = racines. paires.html
# JSON-LD normalisé « Loto » → « Loto France ». 1 seul msgid i18n nouveau : "Fil d'Ariane"
# (aria-label) traduit 6 langues + .mo recompilés. historique.html (Loto statique, legacy
# light sans design system) EXCLU → chantier réalignement séparé. Aucun backend Python/JS.
#
# Sprint SEO Commit 1 (Release 1.6.035, 01/06/2026) — Quick wins SEO Loto FR statique.
# Source : docs/AUDIT_SEO_360_2026-05-30.md. Périmètre 100% frontend, zéro i18n :
# QW1 lien "Paires" (/loto/paires) ajouté au footer Loto partagé (18 pages statiques).
# QW2 6 titres <title> Loto FR ramenés <=60 car. (numeros-les-plus-sortis, news, loto-ia,
# historique, paires, simulateur) en préservant les mots-clés. QW3 meta description paires.html
# recalée 120-160 (170→136 car.). QW5 2 <img> accueil (mascotte PNG + héros JPG) passées en
# <picture> + <source webp> (og-image.webp / hybride-chatbot-lotoia.webp déjà sur disque,
# gain LCP, anti-CLS width/height préservés). Balises meta og:image NON touchées (restent JPG
# pour crawlers sociaux). QW8 rayé = faux positif (résidus "Analyse" uniquement dans fichiers
# legacy non servis ; pages EN live via gettext OK). Descriptions EM live (templates/em) =
# backlog commit i18n dédié (impact 6 langues). Aucun changement Python/JS backend.
#
# V142.F (Release 1.6.034, 26/05/2026) — Fix bug d'ancrage temporel du chatbot.
# Diagnostic READ-ONLY 2026-05-26. Cause A (Loto + EM) : le chemin Gemini
# générique n'injectait aucune date courante dans le system_prompt → le modèle
# hallucinait la date (« 9 février 2026 », « 10 mai 2026 », bloc « Date:/Jour: »
# fabriqué, jour↔date incohérent). Fix : helper _build_temporal_anchor()
# (services/chat_pipeline_shared.py) injecte la date réelle dynamique
# (date.today() + _JOURS_FR + _format_date_fr) dans le system_prompt, bloc balisé
# "NE JAMAIS AFFICHER" (anti-fuite). Cause B (Loto) : dates en dur des exemples
# prompts/chatbot/prompt_hybride.txt (L309/333/447/619) → placeholders descriptifs.
# Prompts EM (mêmes dates) = backlog i18n séparé (Cause A les neutralise).
#
# V142.E (Release 1.6.033, 20/05/2026) — Fix patch PDF EM 2 étoiles tracking calendar admin.
# Anomalie identifiée audit READ-ONLY 2026-05-20 §Axe 5
# (docs/AUDIT_ENGINE_HYBRIDE_PRE_V142_2026-05-20.md) : routes/api_analyse_unified.py:421
# passait `secondary_top[0]` singleton à record_pdf_meta_top → EM enregistrait 1 étoile
# au lieu de 2 dans hybride_selection_history (source='pdf_meta_*'). Impact : calendar
# admin /admin/calendar-perf sous-évaluait matches EM ~50% (_calc_match V137.D accepte
# déjà liste 2 stars). PDF visuel utilisateur NON impacté (services/em_pdf_generator.py OK).
# Fix : (1) signature record_pdf_meta_top `secondary_top: int | list[int] | None`
# rétrocompat singleton (4 tests V136/V137 préservés), (2) call site L421 calcule
# `_sec_count = 2 if game==EM else 1` + slice `secondary_top[:_sec_count]`. Isolation vs
# marinade V131.G-bis confirmée empiriquement (grep services/chat_*, engine/ → 0 match).
#
# V141 A.5 — Fix stats unified endpoint (Release 1.6.032, 18/05/2026, Option 3 hybride).
# Cause racine bug chronique 3/6 cards "-" page /euromillions/statistiques onglet
# "Analyse par numéro" (POURCENTAGE / ÉCART MOYEN / CLASSEMENT) tous numéros 1-50 +
# étoiles 1-12, 6 langues EM. Endpoint `unified_stats_number()` SQL inline minimal
# n'exposait pas ces 3 metrics dérivées que frontend lit sans fallback. Bug introduit
# avec refactor base class stats `dc9219e` (V45), silencieux (0 log warning/error 24h).
# Fix Option 3 : SQL inline PRESERVÉ (rétrocompat 100% 8 clés legacy) + délégation partielle
# `BaseStatsService.get_numero_stats()` pour 4 nouvelles clés (`pourcentage` float,
# `ecart_moyen`, `classement`, `classement_sur`). Anti-hallu strict : try/except → fallback
# 0.0/0/cfg.max_number (jamais None/'-'). Parité Loto FR : `ui/statistiques.html` 4→6 cards.
# +31 tests parametric. Voir diag : `docs/DIAG_STATS_FREQUENCE_AFFICHAGE_2026-05-18.md`.
#
# V141 A.4 Patch V131.G-bis — Fix B-bis Phase G court-circuite Phase T sur weekday relatif
# + Fix Hyp 3 propagation enrichment_context call site non-stream (Release 1.6.031, 18/05/2026).
# Cause racine cas terrain prod 18/05 11:34 (revision hybride-api-eu-00867-cpd) :
#   - User : "donne-moi une grille pour le tirage de mercredi" (Loto FR, SSE streaming).
#   - Phase G + Phase T combo : "mercredi" résolu vers 13/05 PASSÉ (handler weekday relatif)
#     → `[TIRAGE passé]` injecté + V131.G strip `[GRILLE GÉNÉRÉE]` → Gemini ne voit que
#     tirage passé + question gen → hallucine prédiction `10-18-27-36-41` → Check 1
#     `HALLUCINATION_INVENTED` bloque (block techniquement correct, faux positif UX).
# Fix B-bis : `_phase_g_attempted and _is_relative_weekday(message, lang)` → skip Phase T,
#   Phase G porte seule la réponse. Cas legitime "résultats du tirage de mercredi dernier"
#   préservé car `detect_generation` ne match pas.
# Fix Hyp 3 : call site non-stream `chat_pipeline_gemini.py:1036` propage `enrichment_context=`
#   à `_recheck_phase0_draw_accuracy` (gap dormant V131.G Fix 1+3 inactifs sur path non-stream).
# Helper `_is_relative_weekday(msg, lang)` créé dans `base_chat_detect_temporal.py` (6 langs).
# Post-push : re-toggle prod `STRICT_HALLUCINATION_BLOCK=true` (Jyppy ÉTAPE 8 manuel).
#
# V141 A.4 Patch V131.G (Release 1.6.030, 18/05/2026) — rappel :
#   Fix 1 skip Check 2 Phase 2/3/3-bis sans `_DATA_TAG_RE` + Fix 2 symétrie tags
#   (3→15) + Fix 3 skip Check 2 si `[CONTEXTE TIRAGE À VENIR]` présent.
# V141 A.4 UX Fixes (Release 1.6.029, 13/05/2026) — rappel :
#   Fix 1 rating popup 3 tiers (low 1-2 obligatoire / mid / high optionnels) sur 7 widgets +
#   Fix 2 Phase OUT_OF_SCOPE_LOTTERY 25 patterns + cross-sell EM↔Loto + defense-in-depth Phase A.
APP_VERSION = "1.6.089"
APP_NAME = "LotoIA"
VERSION_DATE = "2026-12-24"

# Sitemap lastmod — auto-generated at import time (= deploy time on Cloud Run).
# Override via DEPLOY_DATE env var in CI/CD if needed.
# Depuis 1.6.048 : FALLBACK uniquement (DB down / page absente du dict éditorial).
LAST_DEPLOY_DATE = os.getenv("DEPLOY_DATE", date.today().isoformat())

# Date du dernier article news publié (FR + EM partagent le même rythme éditorial).
# ⚠️ À bumper À LA MAIN à chaque nouvel article (sitemap <lastmod> des pages news).
# Dernier article : « LotoIA renforce sa transparence » (1.6.046, 10/06/2026).
# 1.6.067 : bumpé au 09/11/2026 sans nouvel article (articles corrigés + note de mise à jour).
# 1.6.071 : article « Merci : LotoIA grandit grâce à vous » (14/11/2026).
# 1.6.075 : bumpé au 21/11/2026 sans nouvel article (articles corrigés, mention de mise à jour).
# 1.6.089 : article « HYBRIDE vous souhaite un joyeux Noël… » (24/12/2026).
LAST_NEWS_DATE = "2026-12-24"

# Alias pour compatibilité avec engine/version.py
__version__ = APP_VERSION
