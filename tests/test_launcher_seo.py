"""
Tests — Launcher SEO (V53 Phase 3/3).
hreflang, canonical, OG tags, sitemap, cleanup, version.
"""
import os
import re
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

# ── Patches ─────────────────────────────────────────────────────────────

_static_patch = patch("fastapi.staticfiles.StaticFiles.__init__", return_value=None)
_static_call = patch("fastapi.staticfiles.StaticFiles.__call__", return_value=None)
_db_module_patch = patch.dict(os.environ, {
    "DB_PASSWORD": "fake", "DB_USER": "test", "DB_NAME": "testdb",
    "EM_PUBLIC_ACCESS": "true",
})


def _get_client():
    with _db_module_patch, _static_patch, _static_call:
        import importlib
        import middleware.em_access_control as _em_ac
        importlib.reload(_em_ac)
        import main as main_mod
        importlib.reload(main_mod)
        return TestClient(main_mod.app, raise_server_exceptions=False)


@pytest.fixture(scope="module")
def client():
    return _get_client()


BASE = "https://lotoia.fr"


# =========================================================================
# hreflang
# =========================================================================

class TestHreflang:
    """All 6 launcher pages must have 7 hreflang tags (6 langs + x-default)."""

    @pytest.mark.parametrize("lang", ["fr", "en", "es", "pt", "de", "nl"])
    def test_hreflang_count(self, client, lang):
        resp = client.get(f"/{lang}")
        tags = re.findall(r'<link rel="alternate" hreflang="([^"]+)" href="([^"]+)"', resp.text)
        assert len(tags) == 7, f"/{lang}: expected 7 hreflang tags, got {len(tags)}"

    @pytest.mark.parametrize("lang", ["fr", "en", "es", "pt", "de", "nl"])
    def test_hreflang_all_langs_present(self, client, lang):
        resp = client.get(f"/{lang}")
        tags = re.findall(r'hreflang="([^"]+)"', resp.text)
        for expected in ["fr", "en", "es", "pt", "de", "nl", "x-default"]:
            assert expected in tags, f"/{lang}: missing hreflang={expected}"

    def test_x_default_points_to_fr(self, client):
        """Lot redirection C : x-default du launcher → /fr."""
        resp = client.get("/fr")
        match = re.search(r'hreflang="x-default" href="([^"]+)"', resp.text)
        assert match, "x-default hreflang not found"
        assert match.group(1) == f"{BASE}/fr"

    def test_hreflang_urls_absolute(self, client):
        resp = client.get("/en")
        hrefs = re.findall(r'hreflang="[^"]+" href="([^"]+)"', resp.text)
        for href in hrefs:
            assert href.startswith("https://"), f"hreflang not absolute: {href}"


# =========================================================================
# Canonical
# =========================================================================

class TestCanonical:
    """Each launcher page has its own canonical."""

    @pytest.mark.parametrize("lang", ["fr", "en", "es", "pt", "de", "nl"])
    def test_canonical(self, client, lang):
        resp = client.get(f"/{lang}")
        match = re.search(r'<link rel="canonical" href="([^"]+)"', resp.text)
        assert match, f"/{lang}: canonical not found"
        assert match.group(1) == f"{BASE}/{lang}"


# =========================================================================
# OG tags
# =========================================================================

class TestOGTags:
    """OG url and locale are correct."""

    _OG_LOCALE = {
        "fr": "fr_FR", "en": "en_GB", "es": "es_ES",
        "pt": "pt_PT", "de": "de_DE", "nl": "nl_NL",
    }

    @pytest.mark.parametrize("lang", ["fr", "en", "de"])
    def test_og_locale(self, client, lang):
        resp = client.get(f"/{lang}")
        expected = self._OG_LOCALE[lang]
        assert f'og:locale" content="{expected}"' in resp.text

    @pytest.mark.parametrize("lang", ["fr", "en"])
    def test_og_url(self, client, lang):
        resp = client.get(f"/{lang}")
        assert f'og:url" content="{BASE}/{lang}"' in resp.text


# =========================================================================
# Sitemap
# =========================================================================

class TestSitemapLauncher:
    """Sitemap includes 6 launcher URLs with hreflang."""

    def test_sitemap_contains_launcher_urls(self, client):
        resp = client.get("/sitemap.xml")
        assert resp.status_code == 200
        for lang in ["fr", "en", "es", "pt", "de", "nl"]:
            assert f"{BASE}/{lang}</loc>" in resp.text

    def test_sitemap_launcher_hreflang(self, client):
        resp = client.get("/sitemap.xml")
        # Each launcher URL block should have x-default alternate
        assert resp.text.count('hreflang="x-default"') >= 6

    def test_sitemap_launcher_priority_fr(self, client):
        resp = client.get("/sitemap.xml")
        # Find the /fr block and check priority
        fr_block = resp.text.split(f"{BASE}/fr</loc>")[1].split("</url>")[0]
        assert "<priority>1.0</priority>" in fr_block

    def test_sitemap_launcher_priority_en(self, client):
        resp = client.get("/sitemap.xml")
        en_block = resp.text.split(f"{BASE}/en</loc>")[1].split("</url>")[0]
        assert "<priority>0.9</priority>" in en_block

    def test_sitemap_launcher_priority_es(self, client):
        resp = client.get("/sitemap.xml")
        es_block = resp.text.split(f"{BASE}/es</loc>")[1].split("</url>")[0]
        assert "<priority>0.8</priority>" in es_block

    def test_sitemap_no_old_root_slash(self, client):
        """The old '/' entry should no longer be in sitemap."""
        resp = client.get("/sitemap.xml")
        assert f"{BASE}/</loc>" not in resp.text


# =========================================================================
# Cleanup
# =========================================================================

class TestCleanup:
    """Old static launcher.html is deleted, redirect filet still works."""

    def test_static_launcher_deleted(self):
        assert not os.path.exists("ui/launcher.html"), "ui/launcher.html should be deleted"

    def test_ui_launcher_redirect(self, client):
        """GET /ui/launcher.html still redirects (filet de sécurité)."""
        resp = client.get("/ui/launcher.html", follow_redirects=False)
        assert resp.status_code in (301, 302)


# =========================================================================
# Version
# =========================================================================

class TestFooterLegalLinks:
    """Footer legal links are localized per language."""

    def test_fr_legal_links(self, client):
        resp = client.get("/fr")
        assert 'href="/mentions-legales"' in resp.text
        assert 'href="/politique-confidentialite"' in resp.text
        assert 'href="/politique-cookies"' in resp.text

    @pytest.mark.parametrize("lang", ["en", "es", "pt", "de", "nl"])
    def test_non_fr_no_hardcoded_fr_legal(self, client, lang):
        resp = client.get(f"/{lang}")
        assert 'href="/mentions-legales"' not in resp.text
        assert 'href="/politique-confidentialite"' not in resp.text
        assert 'href="/politique-cookies"' not in resp.text

    @pytest.mark.parametrize("lang", ["en", "es", "pt", "de", "nl"])
    def test_non_fr_legal_uses_lang_prefix(self, client, lang):
        resp = client.get(f"/{lang}")
        # All non-FR legal links should contain the lang prefix
        assert f'href="/{lang}/euromillions/' in resp.text


# =========================================================================
# Version
# =========================================================================

class TestVersion:
    """V53 version bump."""

    def test_app_version(self):
        # Sprint SEO P1a bump : 1.6.035 → 1.6.036 (01/06/2026 — breadcrumb visible QW4+QW9 : fil d'Ariane HTML aligné JSON-LD sur 12 pages Loto FR + 12 templates EM, msgid "Fil d'Ariane" 6 langues, pas de breadcrumb sur homes, paires JSON-LD Loto->Loto France, historique.html legacy exclu)
        # Sprint SEO P1b bump : 1.6.036 → 1.6.037 (01/06/2026 — meta descriptions EM recalées 120-160 codepoints : 5 msgid réécrits accueil/news/historique/paires/hybride + 6 traductions + statistiques EN ; édition .po ciblée + recompile .mo ; rendu vérifié 36 cellules)
        # Sprint SEO P1c bump : 1.6.037 → 1.6.038 (01/06/2026 — FAQ EM étoffée QW12 : 13/15 Q désync -> 33 Q cohérentes visible == JSON-LD, +16 nouvelles Q + fusion chaud/froid + resync, 34 msgid traduits 6 langues wording ANJ strict, striptags-reuse pour 5 visible-only)
        # Fix i18n numéros d'aide Jeu Responsable bump : 1.6.038 → 1.6.039 (01/06/2026, hors sprint SEO — phone+phone_note dans _GAMBLING_HELP, FAQ lit le dict, msgstr footer/disclaimer EN/PT/NL corrigés, chatbot js_i18n org/url alignés ; valeurs vérifiées GamCare/FEJAR/Linha Vida-SICAD/BIÖG/Open Over Gokken ; templates légaux multi-pays = backlog)
        # Fix i18n numéros d'aide CHATBOT bump : 1.6.039 → 1.6.040 (02/06/2026, complément — smoke staging 1.6.039 a révélé 2 sources chatbot non couvertes : prompts Gemini EM prompts/em/{en,es,pt,de,nl}/prompt_hybride_em.txt + Phase A L3 déterministe chat_detectors_em_guardrails.py/chat_responses_em_en.py ; valeurs alignées _GAMBLING_HELP ; legacy EN GambleAware->GamCare ; FR intact)
        # Backtest fidélité + perf bump : 1.6.040 → 1.6.041 (04/06/2026, patch behavior-preserving — T-1 hard-exclude relatif anti future-leak recent_draws + leviers runtime A+B sur backtest signature statistique ; golden test bit-identique + smoke local vert + perf ~81x ; outillage offline tools/ + engine/hybride_base.py ; rien de visible users)
        # Fix CSP connect-src gateway.umami.is bump : 1.6.041 → 1.6.042 (07/06/2026 — Umami a basculé son POST /api/send sur gateway.umami.is, absent de connect-src → collecte cassée silencieusement ~05/06 sans push ; fix main.py connect-src, anciens cloud.umami.is/api-gateway.umami.dev conservés ; push GROUPÉ avec 5 commits R&D offline V_X.F outillage tools/ inertes runtime web)
        # Cockpit Métrique V_X.F bump : 1.6.042 → 1.6.043 (08/06/2026 — page admin /admin/cockpit read-only, parser stateless normalize_run, mur étanche tools/ <-> runtime web, aucun import tools.* runtime)
        # Export PDF cockpit + lien nav bump : 1.6.043 → 1.6.044 (08/06/2026 — bouton « Exporter en PDF » sur /admin/cockpit, POST /admin/cockpit/pdf owner-only re-POST JSON brut → generate_cockpit_pdf Platypus FR-only diffusion-grade, histogramme strato matplotlib Agg → io.BytesIO sans temp file disque, disclaimer ANJ toujours présent + framing neutre ; lien « Cockpit » topnav _base.html ; /analyze byte-identique ; mur étanche cockpit_pdf_generator 0 import tools.*)
        # Panneau Empreinte de génération HYBRIDE bump : 1.6.044 → 1.6.045 (09/06/2026 — étage explicabilité moteur ÉCRAN admin /admin/cockpit lisant engine_explainability, encadré « Lecture rapide » structurel zéro chiffre ANJ, confinement PDF prouvé inchangé, mur étanche cockpit_parser 0 import tools.*)
        # News transparence + lexique bump : 1.6.045 → 1.6.046 (10/06/2026 — article news Loto FR « LotoIA renforce sa transparence » en featured + JSON-LD NewsArticle, PDF lexique copié ui/static/lexique-lotoia-fr.pdf servi /ui/static/, encadré jeu responsable aligné footer exact, volet EM reporté post-i18n, zéro changement Python runtime)
        # Lot SEO générateur bump : 1.6.046 → 1.6.047 (10/06/2026 — audit SEO findings #8+#9 : désambiguïsation /loto Simulateur→Générateur title+H1+og:title+twitter:title+JSON-LD+mini-FAQ « loto IA » préservé ; /loto/exploration 200+canonical → 301 /loto dans main.py, route+mapping retirés de pages.py, ligne Allow robots.txt retirée, _SEO_ROUTES nettoyé ; /loto/analyse intact)
        # Lot SEO #5 lastmod sitemap bump : 1.6.047 → 1.6.048 (11/06/2026 — finding #5 audit SEO on-page : <lastmod> par catégorie dans routes/sitemap.py — dynamiques = date dernier tirage Loto/EM en base (réutilise _fetch_last_draw_date_loto/_em), news = LAST_NEWS_DATE (config/version.py), éditoriales + launcher = _EDITORIAL_LASTMOD dates git harmonisées, fallback LAST_DEPLOY_DATE si DB down ; sitemap toujours 200 ; structure URLs/hreflang/priorités inchangée)
        # V143 bump : 1.6.048 → 1.6.049 (11/06/2026 — retry 429 chat streaming pattern V129.1 opt-in max_retries cap 12s + garde anti-double-émission SSE _yielded_any + timeout 1er-token 15s distinct inter-chunk 8s V131.F + error_detail différencié Vertex429/InterChunkTimeout/VertexError/NoChunks via failure_box + corps exception loggé 5 handlers 429 ; cause : NoChunks 52%/24h = 429 DSQ régional Vertex gemini-2.5-flash europe-west1 incompressible, audits READ-ONLY 11/06)
        # Chantier A bump : 1.6.049 → 1.6.050 (03/10/2026 — chiffres de tirages périmés remplacés par formulations arrondies non-périssables « plus de 1 000 » Loto / « plus de 700 » EM ; contre-vérités de dates corrigées « depuis novembre 2019 » Loto / « sur les 7 dernières années » EM ; date début Loto 4 → 6/11/2019 ; curseurs générateur 100% API ; prompts Gemini EM alignés ; i18n 6 langues)
        # Cycle 2A SEO Phase 1A bump : 1.6.050 → 1.6.051 (05/10/2026 — cluster « statistiques loto » : /loto/statistiques title/H1/meta + FAQ 4 <details> sans JSON-LD ; /accueil H1+corps allégés, title/meta/JSON-LD inchangés ; ancre footer « Statistiques Loto » 18 pages ; bump requis pour invalider l'ETag HTML lié à APP_VERSION)
        # Cycle 2A SEO Phase 1B bump : 1.6.051 → 1.6.052 (06/10/2026 — chiffres clés rendus serveur /loto/statistiques : top/flop 5 + intro dynamique + période first_draw→last_draw, JSON-LD dateModified = dernier tirage + temporalCoverage dynamique ; source unique get_frequency_snapshot partagée avec /api/stats/top-flop ; ETag/Last-Modified/304 gérés par la route via main._DATA_DATED_ROUTES)
        # Cycle 2A SEO lot (b) bump : 1.6.052 → 1.6.053 (10/10/2026 — /loto/numeros-les-plus-sortis rendu serveur : top 10 / flop 10 / Chance faux remplacés par marqueurs __NPS_*__, squelette DOM identique, get_frequency_snapshot + get_secondary_snapshot (pending V135), dateModified = dernier tirage, ETag/304 via _DATA_DATED_ROUTES)
        # LOT GA4 bump : 1.6.053 → 1.6.054 (14/10/2026 — sessions GA4 orphelines « Unassigned » : session_end_lotoia supprimé (sessionEnd no-op), marqueur appareil owner lotoia_internal, consent default depuis le choix stocké + page_view unique après acceptation, file d'attente avant config/page_view, tampon produit > 30 min jeté, page_view bfcache, rating/sponsor comptés page visible seulement ; rupture de série GA4)
        # LOT 1.6.055 bump : 1.6.054 → 1.6.055 (17/10/2026 — routes admin calendrier sur pool principal, garde-fou pytest Vertex/DB, défense SQL fail-closed + pool lecture seule strict, sauts de ligne du flux SSE + dates avec heure, EuroMillions tolérant, exemple « Marco » supprimé, tokens Gemini dans chat_log, encadré sponsor du chat derrière CHAT_SPONSOR_INLINE défaut OFF ; aucun cache-buster touché)
        # LOT 1.6.056 bump : 1.6.055 → 1.6.056 (20/10/2026 — P0-1 anti-hallucination : contrôle 2 Phase 2, appariement date ↔ suite par ligne, grille soumise écartée si date du bloc [ANALYSE DE GRILLE], log PHASE2_GRID_PAIR_SKIPPED ; aucun cache-buster touché)
        # LOT 1.6.057 bump : 1.6.056 → 1.6.057 (21/10/2026 — lot B étape 1 : diagnostic CLIENT_IP_DIAG sans IP, mesure de _GOOGLE_XFF_HOPS, quota de mesure /api/version?cidiag=1, get_client_ip inchangée ; aucun cache-buster touché)
        # LOT 1.6.058 bump : 1.6.057 → 1.6.058 (22/10/2026 — lot B étape 2 : get_client_ip / get_client_ip_from_scope sur hops[-1] de X-Forwarded-For (entrée ajoutée par Google), CF-Connecting-IP jamais lu, diagnostic CLIENT_IP_DIAG désactivé par défaut ; aucun cache-buster touché)
        # LOT 1.6.059 bump : 1.6.058 → 1.6.059 (24/10/2026 — lot redirection : query conservée sur / et 11 redirections legacy, repli FR sans Accept-Language, x-default launcher → /fr, 302 private no-cache ; prompts chatbot sans formule ni poids ; aucun cache-buster touché)
        # LOT 1.6.066 bump : 1.6.065 → 1.6.066 (05/11/2026 — formats de date JJ/MM/AAAA admin + public, H1 prochain tirage, en.po 16 msgstr ; cache-busters admin.js v=23, simulateur.js v=8, app.js v=14, simulateur-em.js v=9, app-em.js v=11)
        # LOT 1.6.067 bump : 1.6.066 → 1.6.067 (09/11/2026 — vérité HYBRIDE : pondération qualitative, news corrigées, « zéro hallucination » retiré pages + .po + prompts, note JSON-LD EM toutes sources ; coûts console recalibrés + 4 appels Vertex tracés ; aucun cache-buster touché)
        # LOT 1.6.068 bump : 1.6.067 → 1.6.068 (10/11/2026 — libellés IA / génération sur /accueil : puce moteur, encart EuroMillions, coquille « équilibre, équilibre », og/twitter:description variante B ; aucun cache-buster touché)
        # LOT 1.6.069 bump : 1.6.068 → 1.6.069 (11/11/2026 — site propre : modale EM 3 ombres, FAQ statistiques lisible en nuit, version-inject /historique, pastille EM, titres résultats nuit, titre console Loto, pitch cap 14s → 503 ; cache-busters sponsor-popup-em.css v=15, sponsor-popup.css v=15)
        # LOT 1.6.070 bump : 1.6.069 → 1.6.070 (12/11/2026 — BOT_IPS : URL Google ipranges déplacées vers /static/crawling/ipranges/ (common-crawlers, special-crawlers), sources user_triggered retirées, échec liste blanche en ERROR ; aucun cache-buster touché)
        # LOT 1.6.071 bump : 1.6.070 → 1.6.071 (14/11/2026 — papier news « Merci : LotoIA grandit grâce à vous » en tête de /news + 6 pages news EM, featured déplacé, NewsArticle en tête, LAST_NEWS_DATE 2026-11-14 ; aucun cache-buster touché)
        # LOT 1.6.072 bump : 1.6.071 → 1.6.072 (16/11/2026 — conformité RGPD / CNIL et transparence IA : GA4 Consent Mode de base, bandeau + page cookies, consentement v2.0, confidentialité, mentions légales, avertissements, FAQ /hybride + /faq, À propos, accroche /fr, prompts, /hybride EM et page Numéros sans « automatique », mode nuit /hybride Loto + EM (questions d'exemple ambre, CTA bleu, boutons du CTA EM corrigés dans les 2 thèmes), liens --legal-link-color ambre en nuit ; cache-busters cookie-consent.js v=8, analytics.js v=5, style.css v=16)
        # LOT 1.6.073 bump : 1.6.072 → 1.6.073 (18/11/2026 — fix chatbot : routage des questions sur un numéro, garde Phase 0-bis / Phase T latest, libellé du bloc [PROCHAIN TIRAGE], règle « numéro sans données » dans les 7 prompts ; aucun cache-buster touché)
        # LOT 1.6.074 bump : 1.6.073 → 1.6.074 (19/11/2026 — fix chatbot : étoiles à deux chiffres au contrôle 2, numéro EM hors FR en Phase 1, prochain tirage EM dans les 6 langues, filtres de sortie traduits, top N des paires en Phase P ; aucun cache-buster touché)
        # LOT 1.6.075 bump : 1.6.074 → 1.6.075 (21/11/2026 — audit journaliste : FAQ /hybride numéros gagnants, news Loto + EM sans chiffres datés (mention « mis à jour le 21 novembre 2026 », dateModified, LAST_NEWS_DATE 2026-11-21), versions affichées, CTA news sans version, « sur les 7 dernières années », « Grounded » / « temps réel » retirés des pages servies (FAQ, À propos, HYBRIDE, loto-ia, euromillions-ia, accroches chatbot, news, launcher), RAG serveur / modèle, _EDITORIAL_LASTMOD des pages modifiées ; aucun cache-buster touché)
        # LOT 1.6.076 bump : 1.6.075 → 1.6.076 (22/11/2026 — presse : textes du chatbot (prompts « grounded » / « temps réel » / « depuis 2019 » / « ce soir », réponses toutes faites, hero EN /en/euromillions/hybride), launcher « statistiques mises à jour après chaque tirage » + 6 .po, widgets EM ES/PT/DE/NL Close / Send traduits ; cache-busters hybride-chatbot-em-{es,pt,de,nl}.js v=1.4 ; test passé en plancher)
        # LOT 1.6.077 bump : 1.6.076 → 1.6.077 (23/11/2026 — chat_log.traffic_source, compteurs admin, export CSV technique ; aucune modification des réponses du chatbot ; cache-buster admin.js v=24)
        # LOT 1.6.078 bump : 1.6.077 → 1.6.078 (26/11/2026 — anti-réintro par début de ligne en flux, relance 429 de la génération SQL + error_detail SqlVertex429, ordinaux et séparateurs des pages EM statistiques / paires, « 1er » Loto ; aucun cache-buster touché)
        # LOT 1.6.079 bump : 1.6.078 → 1.6.079 (01/12/2026 — flux interrompu : relance stricte / événement « interrupted », error_detail Stream* / TagLeak / Sql*, filtres de sortie du bloc SQL et des balises de contexte ; cache-busters hybride-chatbot.js v=4.6, hybride-chatbot-em(-es/-pt/-de/-nl).js v=1.5, hybride-chatbot-em-en.js v=1.4)
        # LOT 1.6.080 bump : 1.6.079 → 1.6.080 (06/12/2026 — marqueur « moins » → ASC, [CONTENU FILTRÉ] filtré, get_environment STAGING, 429 contact traduit, JSON-LD EM traduits, champ ai_generated + data-ai-generated (art. 50(2)) ; cache-busters contact-form v=5 et 13 JS ; title / H1 inchangés)
        from config.version import APP_VERSION
        assert tuple(int(p) for p in APP_VERSION.split(".")) >= (1, 6, 80)  # plancher (lot 1.6.080)
