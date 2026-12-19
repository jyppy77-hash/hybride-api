/**
 * LotoIA 1.6.086 — Rideaux a la frontiere index <-> modules (regle Jyppy du 19/12).
 *
 * R1 index -> carte Loto / EM : fermeture ici (1.3s), ouverture sur l'accueil du module.
 * R2 module -> meme module : rien (seuls les liens vers "/" ou "/{lang}" declenchent, hors index).
 * R3 module -> index ("<- Modules", lien "/" du pied de page) : fermeture ici, ouverture sur l'index sans intro V2.
 * R4 arrivee directe : rien (marqueur absent ou perime).
 * R5 Precedent (bfcache) : pageshow persisted -> overlay retire, verrou leve, marqueur supprime.
 * R6 prefers-reduced-motion : aucun rideau.
 *
 * Marqueur : sessionStorage 'lotoia_rideau' = "heure|destination" (destination 'module' depuis une carte de
 * l'index, 'index' depuis une page module), ecrit juste avant location.assign. Le script inline du <head> des
 * 3 pages d'arrivee le lit, le supprime, verifie la destination et pose html.lotoia-rideau (voile).
 * Filet de recuperation : si la page est toujours la 6 s apres location.assign, rideaux rouverts, sans
 * nouvelle navigation ; pagehide (depart reel) l'annule.
 * Pause : la fermeture terminee, rideaux tenus fermes HOLD_MS (0.5s) avant le marqueur et la navigation ;
 * pagehide, pageshow persisted et le nettoyage annulent la pause en cours. Arrivee inchangee.
 */
(function () {
    'use strict';

    var KEY = 'lotoia_rideau';
    var ARRIVAL_CLASS = 'lotoia-rideau';
    var TRANSITION = 'transform 1.3s cubic-bezier(0.77,0,0.175,1)';
    var SAFETY_MS = 1500;
    var ARRIVAL_MAX_DELAY_MS = 2000; /* au-dela, le voile CSS (2.5s) a pu tomber : pas d'ouverture */
    var RECOVERY_MS = 6000;
    var HOLD_MS = 500; /* pause rideaux fermes entre la fin de la fermeture et la navigation */
    var HOME_HREF = /^\/(fr|en|es|pt|de|nl)?$/;

    var busy = false;
    var ov = null;
    var timer = null;
    var recovery = null;
    var hold = null;
    var me = document.currentScript || document.querySelector('script[src^="/ui/static/rideaux.js"]');
    var isIndex = !!document.querySelector('a.engine-card');

    function reduced() {
        return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    }

    /* « Release X », lue a chaque construction des rideaux (et non plus une fois au chargement) :
       1. data-version NON VIDE du <script> (gabarit Jinja) ;
       2. sinon <span class="app-version"> (motif v?X.Y.Z ; sur ui/paires.html il est rempli par version-inject.js,
          qui ecrit 'v' + version) ;
       3. sinon chaine vide -> favicon seul. */
    function readVersion() {
        var dv = me ? (me.getAttribute('data-version') || '').trim() : '';
        if (dv) return dv;
        var span = document.querySelector('.app-version');
        var m = /^v?(\d+\.\d+\.\d+)$/.exec(span ? (span.textContent || '').trim() : '');
        return m ? m[1] : '';
    }

    function build(closed) {
        var version = readVersion();
        var curtainBase = 'position:absolute;top:0;height:100%;overflow:hidden;'
            + 'background:#0a0e1a;transition:' + TRANSITION + ';';
        var imgSize = 'width:clamp(120px,25vw,250px);height:auto;display:block;';
        var relStyle = 'font-size:clamp(0.8rem,1.5vw,1.2rem);color:rgba(255,255,255,0.7);'
            + 'font-family:monospace;letter-spacing:0.1em;white-space:nowrap;';

        var o = document.createElement('div');
        o.id = 'lotoia-rideaux';
        o.setAttribute('aria-hidden', 'true');
        o.style.cssText = 'position:fixed;inset:0;z-index:99999;overflow:hidden;';

        function half(left) {
            var c = document.createElement('div');
            var out = left ? 'translateX(-100%)' : 'translateX(100%)';
            c.style.cssText = curtainBase + (left ? 'left:0;' : 'right:0;') + 'width:50.1%;'
                + 'transform:' + (closed ? 'translateX(0)' : out) + ';';

            var f = document.createElement('div');
            f.style.cssText = left
                ? 'position:absolute;top:50%;left:100%;transform:translate(-50%,-55%);'
                : 'position:absolute;top:50%;right:100%;transform:translate(50%,-55%);';
            var img = document.createElement('img');
            img.src = '/ui/static/favicon.svg';
            img.alt = '';
            img.style.cssText = imgSize;
            f.appendChild(img);
            c.appendChild(f);

            if (version) {
                var r = document.createElement('div');
                r.style.cssText = (left
                    ? 'position:absolute;top:50%;left:100%;transform:translate(-50%,calc(-55% + clamp(80px,14vw,140px)));'
                    : 'position:absolute;top:50%;right:100%;transform:translate(50%,calc(-55% + clamp(80px,14vw,140px)));')
                    + relStyle;
                r.textContent = 'Release ' + version;
                c.appendChild(r);
            }
            return c;
        }

        var cL = half(true);
        var cR = half(false);
        o.appendChild(cL);
        o.appendChild(cR);
        return { o: o, cL: cL, cR: cR };
    }

    function removeOverlay() {
        clearTimeout(timer);
        timer = null;
        if (ov && ov.parentNode) ov.parentNode.removeChild(ov);
        ov = null;
        busy = false;
    }

    /* Transition des deux rideaux ; fin = transitionend (transform) du rideau gauche ou filet de 1500 ms */
    function animate(p, toLeft, toRight, done) {
        var fired = false;
        function end() {
            if (fired) return;
            fired = true;
            clearTimeout(timer);
            timer = null;
            done();
        }
        p.cL.addEventListener('transitionend', function (ev) {
            if (ev.target === p.cL && ev.propertyName === 'transform') end();
        });
        void p.cL.offsetWidth; /* reflow force : etat de depart pris en compte */
        p.cL.style.transform = toLeft;
        p.cR.style.transform = toRight;
        timer = setTimeout(end, SAFETY_MS);
    }

    /* Ouverture (inverse exact de la fermeture) puis retrait de l'overlay et levee du verrou */
    function openCurtains(p) {
        animate(p, 'translateX(-100%)', 'translateX(100%)', removeOverlay);
    }

    function setMark(dest) {
        try {
            sessionStorage.setItem(KEY, String(Date.now()) + '|' + dest);
        } catch (e) {
            /* stockage indisponible : la navigation se fait, sans ouverture a l'arrivee */
        }
    }

    function clearMark() {
        try {
            sessionStorage.removeItem(KEY);
        } catch (e) {
            /* stockage indisponible : rien a supprimer */
        }
    }

    function cancelRecovery() {
        clearTimeout(recovery);
        recovery = null;
    }

    /* Pause rideaux fermes en cours (HOLD_MS) : annulee par pagehide, pageshow persisted et le nettoyage */
    function cancelHold() {
        clearTimeout(hold);
        hold = null;
    }

    /* Filet de recuperation : la page est toujours la RECOVERY_MS apres location.assign (navigation bloquee,
       annulee ou tres lente) -> marqueur efface, rideaux rouverts, overlay retire, verrou leve.
       Ne relance JAMAIS de navigation. */
    function recover() {
        recovery = null;
        clearMark();
        if (!ov) {
            busy = false;
            return;
        }
        var p = { o: ov, cL: ov.firstChild, cR: ov.lastChild };
        try {
            openCurtains(p);
        } catch (err) {
            removeOverlay(); /* nettoyage : page rendue utilisable sans animation */
        }
    }

    function armRecovery() {
        cancelRecovery();
        recovery = setTimeout(recover, RECOVERY_MS);
    }

    function isTrigger(a) {
        if (isIndex) return a.classList.contains('engine-card');
        return HOME_HREF.test(a.getAttribute('href') || '');
    }

    function onClick(e) {
        /* Nouvel onglet, clic milieu, modificateurs, clic deja traite : comportement natif */
        if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
        var a = e.target && e.target.closest ? e.target.closest('a[href]') : null;
        if (!a || !isTrigger(a)) return;
        if (a.target && a.target !== '_self') return;
        /* R6 : navigation native, sans rideau */
        if (reduced()) return;
        /* Verrou : 2e clic ou Entree pendant une animation ignore */
        if (busy) {
            e.preventDefault();
            return;
        }
        var href = a.href;
        var dest = isIndex ? 'module' : 'index';
        /* Overlay construit et insere AVANT preventDefault : en cas d'erreur, le lien reste natif */
        var p = build(false);
        document.body.prepend(p.o);
        e.preventDefault();
        busy = true;
        ov = p.o;

        /* Une seule navigation par clic, quel que soit le chemin (normal ou catch) */
        var navigated = false;
        function go() {
            if (navigated) return;
            navigated = true;
            window.location.assign(href);
        }
        /* Nettoyage apres exception : preventDefault deja fait, on navigue nous-memes, une seule fois */
        function cleanupAndGo() {
            cancelHold();
            cancelRecovery();
            removeOverlay();
            clearMark();
            go();
        }

        try {
            animate(p, 'translateX(0)', 'translateX(0)', function () {
                try {
                    /* Fermeture terminee : pause HOLD_MS rideaux fermes, puis marqueur, filet et navigation */
                    hold = setTimeout(function () {
                        hold = null;
                        try {
                            setMark(dest);
                            armRecovery();
                            go();
                        } catch (err) {
                            cleanupAndGo();
                        }
                    }, HOLD_MS);
                } catch (err) {
                    cleanupAndGo();
                }
            });
        } catch (err) {
            cleanupAndGo();
        }
    }

    /* Ouverture a l'arrivee : seulement si le <head> a pose html.lotoia-rideau (marqueur valide, hors R6) */
    function arrive() {
        var root = document.documentElement;
        if (!root.classList.contains(ARRIVAL_CLASS)) return;
        var t0 = window.__lotoiaRideauT0 || 0;
        if (reduced() || !t0 || Date.now() - t0 > ARRIVAL_MAX_DELAY_MS) {
            root.classList.remove(ARRIVAL_CLASS);
            return;
        }
        var p = build(true);
        document.body.prepend(p.o);
        busy = true;
        ov = p.o;
        try {
            root.classList.remove(ARRIVAL_CLASS);
            openCurtains(p);
        } catch (err) {
            /* Nettoyage : overlay et classe retires, page visible */
            removeOverlay();
            root.classList.remove(ARRIVAL_CLASS);
        }
    }

    /* Depart reel de la page : ni la pause en cours ni le filet de recuperation n'ont plus lieu d'etre */
    window.addEventListener('pagehide', function () {
        cancelHold();
        cancelRecovery();
    });

    /* R5 : retour par Precedent (bfcache) -> page ouverte, sans animation */
    window.addEventListener('pageshow', function (e) {
        if (!e.persisted) return;
        cancelHold();
        cancelRecovery();
        removeOverlay();
        document.documentElement.classList.remove(ARRIVAL_CLASS);
        clearMark();
    });

    document.addEventListener('click', onClick);
    arrive();
})();
