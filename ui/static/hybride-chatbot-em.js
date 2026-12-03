/* ══════════════════════════════════════════════════════════════
   HYBRIDE Chatbot Widget — EuroMillions (vanilla, IIFE, ES5+)
   Auto-init sur #hybride-chatbot-root.
   Aucune dependance. Aucune pollution globale.
   Endpoint : /api/euromillions/hybride-chat
   Storage  : hybride-history-em
   ══════════════════════════════════════════════════════════════ */

(function () {
    'use strict';

    /* ── Attendre le DOM ── */
    function onReady(fn) {
        if (document.readyState !== 'loading') { fn(); }
        else { document.addEventListener('DOMContentLoaded', fn); }
    }

    onReady(function () {

        /* ── Point d'ancrage + guard anti-double-init ── */
        var root = document.getElementById('hybride-chatbot-root');
        if (!root) return;
        if (root.getAttribute('data-hybride-init') === '1') return;
        root.setAttribute('data-hybride-init', '1');

        /* ── i18n labels (from window.LotoIA_i18n injected by Jinja2) ── */
        var LI = window.LotoIA_i18n || {};

        /* ══════════════════════════════════
           HTML du widget
           ══════════════════════════════════ */

        // Bulle flottante
        var bubble = document.createElement('button');
        bubble.className = 'hybride-bubble';
        bubble.setAttribute('aria-label', LI.chatbot_bubble_label || 'Ouvrir le chatbot HYBRIDE EuroMillions');
        bubble.innerHTML = '<span>\uD83E\uDD16</span>';

        // Fenetre
        var win = document.createElement('div');
        win.className = 'hybride-window';
        win.innerHTML =
            '<div class="hybride-header">' +
                '<span class="hybride-header-title">\uD83E\uDD16 HYBRIDE \u2014 EuroMillions</span>' +
                '<div class="hybride-header-actions">' +
                    '<button class="hybride-header-clear" aria-label="' + (LI.chatbot_clear_title || 'Nouvelle conversation') + '" title="' + (LI.chatbot_clear_title || 'Nouvelle conversation') + '">\uD83D\uDDD1\uFE0F</button>' +
                    '<button class="hybride-header-close" aria-label="' + (LI.chatbot_close_label || 'Fermer') + '">\u2715</button>' +
                '</div>' +
            '</div>' +
            '<div class="hybride-messages"></div>' +
            '<div class="hybride-input-area">' +
                '<input class="hybride-input" type="text" placeholder="' + (LI.chatbot_placeholder || 'Pose ta question EuroMillions...') + '" autocomplete="off">' +
                '<button class="hybride-send" aria-label="' + (LI.chatbot_send_label || 'Envoyer') + '">\u27A4</button>' +
            '</div>';

        // Injecter dans le root
        root.appendChild(bubble);
        root.appendChild(win);

        /* ── References DOM internes ── */
        var closeBtn = win.querySelector('.hybride-header-close');
        var clearBtn = win.querySelector('.hybride-header-clear');
        var messagesArea = win.querySelector('.hybride-messages');
        var input = win.querySelector('.hybride-input');
        var sendBtn = win.querySelector('.hybride-send');

        var isOpen = false;

        /* ══════════════════════════════════
           Helpers
           ══════════════════════════════════ */

        function getTime() {
            var d = new Date();
            var h = d.getHours();
            var m = d.getMinutes();
            return (h < 10 ? '0' : '') + h + ':' + (m < 10 ? '0' : '') + m;
        }

        function scrollToBottom() {
            messagesArea.scrollTop = messagesArea.scrollHeight;
        }

        function addMessage(text, sender) {
            var msg = document.createElement('div');
            msg.className = 'hybride-msg hybride-msg-' + sender;
            msg.innerHTML =
                '<span>' + escapeHtml(text) + '</span>' +
                '<span class="hybride-msg-time">' + getTime() + '</span>';
            messagesArea.appendChild(msg);
            scrollToBottom();
        }

        function createBotBubble() {
            var msg = document.createElement('div');
            msg.className = 'hybride-msg hybride-msg-bot';
            var textSpan = document.createElement('span');
            var timeSpan = document.createElement('span');
            timeSpan.className = 'hybride-msg-time';
            timeSpan.textContent = getTime();
            msg.appendChild(textSpan);
            msg.appendChild(timeSpan);
            messagesArea.appendChild(msg);
            scrollToBottom();
            return msg;
        }

        function updateBubbleText(msgEl, text) {
            var span = msgEl.querySelector('span:first-child');
            span.textContent = text;
            scrollToBottom();
        }

        function escapeHtml(str) {
            var div = document.createElement('div');
            div.appendChild(document.createTextNode(str));
            return div.innerHTML;
        }

        function showTyping() {
            var el = document.createElement('div');
            el.className = 'hybride-typing';
            el.id = 'hybride-typing-indicator-em';
            el.innerHTML =
                '<span class="hybride-typing-dot"></span>' +
                '<span class="hybride-typing-dot"></span>' +
                '<span class="hybride-typing-dot"></span>';
            messagesArea.appendChild(el);
            scrollToBottom();
        }

        function removeTyping() {
            var el = document.getElementById('hybride-typing-indicator-em');
            if (el && el.parentNode) el.parentNode.removeChild(el);
        }

        /* ══════════════════════════════════
           Toggle ouverture / fermeture
           ══════════════════════════════════ */

        function toggle() {
            isOpen = !isOpen;
            if (isOpen) {
                root.classList.add('hybride-fullscreen');
                win.classList.add('visible');
                bubble.classList.add('open');
                adjustViewport();
                input.focus();
                chatOpenTime = Date.now();
                sponsorViews = 0;
                trackEvent('hybride_em_chat_open', {
                    page: detectPage(),
                    has_history: chatHistory.length > 1
                });
                if (window.LotoIA_track) LotoIA_track('chatbot-open', {module: 'euromillions'});
            } else {
                win.classList.remove('visible');
                bubble.classList.remove('open');
                root.classList.remove('hybride-fullscreen');
                if (window.LotoIA_track) LotoIA_track('chatbot-close', {module: 'euromillions'});
                trackEvent('hybride_em_chat_session', {
                    page: detectPage(),
                    message_count: messageCount,
                    session_duration_seconds: chatOpenTime ? Math.round((Date.now() - chatOpenTime) / 1000) : 0,
                    sponsor_views: sponsorViews
                });
            }
        }

        function close() {
            if (!isOpen) return;
            isOpen = false;
            win.classList.remove('visible');
            bubble.classList.remove('open');
            root.classList.remove('hybride-fullscreen');
            if (window.LotoIA_track) LotoIA_track('chatbot-close', {module: 'euromillions'});
            trackEvent('hybride_em_chat_session', {
                page: detectPage(),
                message_count: messageCount,
                session_duration_seconds: chatOpenTime ? Math.round((Date.now() - chatOpenTime) / 1000) : 0,
                sponsor_views: sponsorViews
            });
        }

        /* ══════════════════════════════════
           Detection de page EM + historique
           ══════════════════════════════════ */

        function detectPage() {
            var path = window.location.pathname;
            if (path.indexOf('/euromillions/generateur') !== -1) return 'euromillions';
            if (path.indexOf('/euromillions/simulateur') !== -1) return 'simulateur-em';
            if (path.indexOf('/euromillions/statistiques') !== -1) return 'statistiques-em';
            if (path.indexOf('/euromillions/historique') !== -1) return 'historique-em';
            if (path.indexOf('/euromillions/faq') !== -1) return 'faq-em';
            if (path.indexOf('/euromillions/news') !== -1) return 'news-em';
            return 'accueil-em';
        }

        var chatHistory = [];
        var WELCOME_TEXT = LI.chatbot_welcome || 'Bienvenue ! Je suis HYBRIDE, l\u2019assistant IA de LotoIA \u2014 module EuroMillions. Pose-moi tes questions sur l\u2019EuroMillions, les statistiques ou le moteur HYBRIDE \uD83C\uDF1F';
        var STORAGE_KEY = 'hybride-history-em' + (window.LotoIA_lang && window.LotoIA_lang !== 'fr' ? '-' + window.LotoIA_lang : '');

        /* ── GA4 session tracking state ── */
        var chatOpenTime = 0;
        var sponsorViews = 0;
        var messageCount = 0;

        function saveHistory() {
            try {
                var toSave = chatHistory.length > 50 ? chatHistory.slice(-50) : chatHistory;
                sessionStorage.setItem(STORAGE_KEY, JSON.stringify(toSave));
            } catch (e) { /* quota exceeded — silent */ }
        }

        /* ── Analytics helper (safe, ne bloque jamais) ── */
        function trackEvent(name, params) {
            try {
                if (window.LotoIAAnalytics && window.LotoIAAnalytics.track) {
                    window.LotoIAAnalytics.track(name, params || {});
                }
            } catch (e) { /* analytics must never break chat */ }
        }

        /* ══════════════════════════════════
           Envoi message (API EuroMillions)
           ══════════════════════════════════ */

        function extractSponsorId(text) {
            var m = text.match(/\[SPONSOR:([^\]]+)\]/);
            return m ? m[1] : null;
        }
        function hasSponsor(text) {
            return extractSponsorId(text) !== null;
        }

        function send() {
            var text = input.value.trim();
            if (!text) return;

            addMessage(text, 'user');
            input.value = '';
            messageCount++;

            showTyping();
            trackEvent('hybride_em_chat_message', {
                page: detectPage(),
                message_length: text.length,
                message_count: messageCount
            });
            if (window.LotoIA_track) LotoIA_track('chatbot-message', {module: 'euromillions'});

            var controller = new AbortController();
            var timeoutId = setTimeout(function () { controller.abort(); }, 30000);

            fetch('/api/euromillions/hybride-chat', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    message: text,
                    page: detectPage(),
                    history: chatHistory,
                    lang: document.documentElement.lang || 'fr'
                }),
                signal: controller.signal
            })
            .then(function (res) {
                clearTimeout(timeoutId);
                if (res.status === 429) {
                    return res.json().then(function (body) {
                        removeTyping();
                        addMessage('\uD83D\uDED1 ' + (body.message || 'Rate limit exceeded'), 'bot');
                    });
                }
                if (!res.ok) throw new Error('HTTP ' + res.status);

                var reader = res.body.getReader();
                var decoder = new TextDecoder();
                var botText = '';
                var msgEl = null;
                var buffer = '';
                var interrupted = false;  // 1.6.079 (D6) - flux interrompu cote serveur
                var aiGenerated = null;  // 1.6.080 (D17) - champ ai_generated de l'evenement final

                function processStream() {
                    return reader.read().then(function (result) {
                        if (result.done) {
                            finalize();
                            return;
                        }

                        buffer += decoder.decode(result.value, { stream: true });
                        var parts = buffer.split('\n\n');
                        buffer = parts.pop();

                        for (var i = 0; i < parts.length; i++) {
                            var lines = parts[i].split('\n');
                            for (var j = 0; j < lines.length; j++) {
                                var line = lines[j].trim();
                                if (line.indexOf('data: ') === 0) {
                                    try {
                                        var evt = JSON.parse(line.substring(6));
                                        if (evt.chunk) {
                                            botText += evt.chunk;
                                            if (!msgEl) {
                                                removeTyping();
                                                msgEl = createBotBubble();
                                            }
                                            updateBubbleText(msgEl, botText);
                                        }
                                        if (evt.is_done) {
                                            if (evt.interrupted) interrupted = true;  // 1.6.079 (D6)
                                            if (typeof evt.ai_generated === 'boolean') aiGenerated = evt.ai_generated;  // 1.6.080 (D17)
                                            finalize();
                                            return;
                                        }
                                    } catch (e) { /* ignore parse errors */ }
                                }
                            }
                        }
                        return processStream();
                    });
                }

                function finalize() {
                    if (!botText) botText = LI.chatbot_error_empty || '\uD83E\uDD16 R\u00e9ponse indisponible.';
                    if (!msgEl) {
                        removeTyping();
                        addMessage(botText, 'bot');
                    }
                    // 1.6.080 (D17, art. 50(2)) - marquage lisible par machine de la bulle (aucun texte visible)
                    var aiBubble = msgEl || messagesArea.lastElementChild;
                    if (aiBubble && aiGenerated !== null) aiBubble.setAttribute('data-ai-generated', aiGenerated ? 'true' : 'false');
                    var sponsorId = extractSponsorId(botText);
                    if (sponsorId) {
                        botText = botText.replace(/\[SPONSOR:[^\]]+\]/, '');
                        if (msgEl) updateBubbleText(msgEl, botText);
                    }
                    // 1.6.079 (D6) - reponse interrompue : rien n'entre dans l'historique renvoye au serveur
                    if (!interrupted) {
                        chatHistory.push({ role: 'user', content: text });
                        chatHistory.push({ role: 'assistant', content: botText });
                        if (chatHistory.length > 20) chatHistory = [chatHistory[0]].concat(chatHistory.slice(-19));
                        saveHistory();

                        // 1.6.079 (C5) - compteur et suivi sponsor seulement pour une reponse complete
                        if (sponsorId) {
                            sponsorViews++;
                            trackEvent('hybride_em_chat_sponsor_view', {
                                page: detectPage(),
                                sponsor_id: sponsorId,
                                message_position: messageCount
                            });
                            fetch('/api/sponsor/track', {
                                method: 'POST',
                                headers: {'Content-Type': 'application/json'},
                                keepalive: true,
                                body: JSON.stringify({
                                    event_type: 'sponsor-inline-shown',
                                    sponsor_id: sponsorId,
                                    page: window.location.pathname,
                                    lang: document.documentElement.lang || 'fr',
                                    device: /Mobi/.test(navigator.userAgent) ? 'mobile' : 'desktop'
                                })
                            }).catch(function() {});
                            if (typeof LotoIA_track === 'function') LotoIA_track('sponsor-inline-shown', { sponsor_id: sponsorId, product_code: sponsorId });
                        }
                    }

                    if (messageCount === 5) {
                        setTimeout(function () { showRatingWidget(); }, 1500);
                    }
                    if (messageCount === 3) {
                        setTimeout(function () { showContactLink(); }, 2000);
                    }
                }

                return processStream();
            })
            .catch(function () {
                clearTimeout(timeoutId);
                removeTyping();
                addMessage(LI.chatbot_error_connection || '\uD83E\uDD16 Connexion interrompue. R\u00e9essaie dans quelques secondes !', 'bot');
                showContactLink();
                trackEvent('hybride_em_chat_error', { page: detectPage() });
            });
        }

        function showContactLink() {
            if (messageCount < 3 && !document.querySelector('.hybride-contact-link')) return;
            var link = document.createElement('div');
            link.className = 'hybride-msg hybride-msg-bot hybride-contact-link';
            var a = document.createElement('a');
            a.href = '#';
            a.textContent = LI.contact_chatbot_link || 'Un souci ? Contactez-nous \u2192';
            a.style.cssText = 'color:#94a3b8;font-size:0.82rem;text-decoration:underline;cursor:pointer;';
            a.addEventListener('click', function(e) {
                e.preventDefault();
                if (window.LotoIAContact) LotoIAContact.openModal('chatbot');
            });
            link.appendChild(a);
            messagesArea.appendChild(link);
            scrollToBottom();
        }

        /* ══════════════════════════════════
           Systeme de notation (rating widget)
           ══════════════════════════════════ */

        var RATING_SOURCE = 'chatbot_em';
        var RATING_STORAGE_KEY = 'lotoia_rated_' + RATING_SOURCE;
        var ratingShown = false;

        function showRatingWidget() {
            if (ratingShown) return;
            if (sessionStorage.getItem(RATING_STORAGE_KEY)) return;
            if (sessionStorage.getItem('lotoia_rated_chatbot_loto')) return;
            if (sessionStorage.getItem('lotoia_rated_popup_accueil')) return;
            ratingShown = true;

            var widget = document.createElement('div');
            widget.className = 'hybride-msg hybride-msg-bot hybride-rating-widget';
            widget.id = 'hybride-rating-widget-em';

            var question = document.createElement('div');
            question.className = 'rating-question';
            question.textContent = LI.chatbot_rating_question || 'Tu kiffes HYBRIDE EuroMillions ? Note ton exp\u00e9rience !';
            widget.appendChild(question);

            var starsDiv = document.createElement('div');
            starsDiv.className = 'rating-stars';
            starsDiv.id = 'hybride-rating-stars-em';

            for (var i = 1; i <= 5; i++) {
                var star = document.createElement('span');
                star.className = 'rating-star';
                star.setAttribute('data-value', String(i));
                star.textContent = '\u2605';
                (function (val) {
                    star.addEventListener('mouseover', function () { highlightStarsEm(val); });
                    star.addEventListener('mouseout', function () { resetStarsEm(); });
                    star.addEventListener('click', function () { submitChatRatingEm(val); });
                })(i);
                starsDiv.appendChild(star);
            }
            widget.appendChild(starsDiv);

            var labels = document.createElement('div');
            labels.className = 'rating-labels';
            var labelBof = document.createElement('span');
            labelBof.textContent = LI.chatbot_rating_low || 'Bof';
            var labelTop = document.createElement('span');
            labelTop.textContent = LI.chatbot_rating_high || 'Top !';
            labels.appendChild(labelBof);
            labels.appendChild(labelTop);
            widget.appendChild(labels);

            var feedback = document.createElement('div');
            feedback.className = 'rating-feedback';
            feedback.id = 'hybride-rating-feedback-em';
            feedback.style.display = 'none';
            widget.appendChild(feedback);

            messagesArea.appendChild(widget);
            scrollToBottom();
        }

        function highlightStarsEm(n) {
            var stars = document.querySelectorAll('#hybride-rating-stars-em .rating-star');
            for (var i = 0; i < stars.length; i++) {
                if (i < n) { stars[i].classList.add('active'); }
                else { stars[i].classList.remove('active'); }
            }
        }

        function resetStarsEm() {
            var selected = document.querySelector('#hybride-rating-stars-em .rating-star.selected');
            if (selected) return;
            var stars = document.querySelectorAll('#hybride-rating-stars-em .rating-star');
            for (var i = 0; i < stars.length; i++) { stars[i].classList.remove('active'); }
        }

        function submitChatRatingEm(rating) {
            // V141 A.4 UX Fix 1 — 3 tiers : low (1-2) obligatoire 20 chars, mid (3) / high (4-5) optionnel
            var stars = document.querySelectorAll('#hybride-rating-stars-em .rating-star');
            for (var i = 0; i < stars.length; i++) {
                if (i < rating) {
                    stars[i].classList.add('selected');
                    stars[i].classList.add('active');
                } else {
                    stars[i].classList.remove('selected');
                    stars[i].classList.remove('active');
                }
            }
            showRatingCommentSectionEm(rating);
        }

        function showRatingCommentSectionEm(rating) {
            // V141 A.4 UX Fix 1 — popup 3 tiers (low 1-2 obligatoire / mid 3 / high 4-5 optionnel)
            var widget = document.getElementById('hybride-rating-widget-em');
            if (!widget) return;
            if (document.getElementById('hybride-rating-comment-section')) return;

            var tier = rating <= 2 ? 'low' : (rating === 3 ? 'mid' : 'high');
            var isMandatory = (tier === 'low');
            var MIN_CHARS = 20;

            var section = document.createElement('div');
            section.id = 'hybride-rating-comment-section';
            section.className = 'hybride-rating-comment-section hybride-rating-tier-' + tier;

            if (isMandatory) {
                var dismissBtn = document.createElement('button');
                dismissBtn.className = 'hybride-rating-comment-dismiss';
                dismissBtn.setAttribute('aria-label', LI.rating_close || 'Fermer');
                dismissBtn.textContent = '✕';
                dismissBtn.addEventListener('click', function () { dismissRatingCommentEm(); });
                section.appendChild(dismissBtn);
            }

            var prompt = document.createElement('div');
            prompt.className = 'hybride-rating-comment-prompt';
            if (tier === 'low') {
                prompt.textContent = LI.chatbot_rating_prompt_low || 'Qu\'est-ce qui n\'a pas marché ?';
            } else if (tier === 'mid') {
                prompt.textContent = LI.chatbot_rating_prompt_mid || 'Une suggestion pour qu\'on s\'améliore ? (optionnel)';
            } else {
                prompt.textContent = LI.chatbot_rating_prompt_high || 'Un mot pour nous faire plaisir ? (optionnel) 🤩';
            }
            section.appendChild(prompt);

            var textarea = document.createElement('textarea');
            textarea.id = 'hybride-rating-comment-input';
            textarea.className = 'hybride-rating-comment-input';
            textarea.maxLength = 500;
            textarea.rows = 3;
            section.appendChild(textarea);

            var errorMsg = null;
            if (isMandatory) {
                errorMsg = document.createElement('div');
                errorMsg.className = 'hybride-rating-comment-error';
                errorMsg.textContent = LI.chatbot_rating_min_chars || 'Min. 20 caractères s\'il te plaît 😊';
                section.appendChild(errorMsg);
            }

            var footer = document.createElement('div');
            footer.className = 'hybride-rating-comment-footer';

            var counter = document.createElement('span');
            counter.className = 'hybride-rating-comment-counter';
            if (isMandatory) counter.classList.add('too-short');
            counter.textContent = '0 / 500';

            var submitted = false;
            var btnGroup = document.createElement('span');
            btnGroup.className = 'hybride-rating-comment-buttons';

            if (!isMandatory) {
                var skipBtn = document.createElement('button');
                skipBtn.className = 'hybride-rating-comment-skip';
                skipBtn.textContent = LI.chatbot_rating_skip || 'Passer';
                skipBtn.addEventListener('click', function () {
                    if (submitted) return;
                    submitted = true;
                    skipBtn.disabled = true;
                    _sendRatingPayloadEm(rating, '');
                });
                btnGroup.appendChild(skipBtn);
            }

            var submitBtn = document.createElement('button');
            submitBtn.className = 'hybride-rating-comment-submit';
            submitBtn.textContent = LI.chatbot_rating_send || 'Envoyer';
            if (isMandatory) submitBtn.disabled = true;
            submitBtn.addEventListener('click', function () {
                if (submitted) return;
                var comment = textarea.value.trim();
                if (isMandatory && comment.length < MIN_CHARS) {
                    if (errorMsg) errorMsg.classList.add('visible');
                    textarea.classList.add('has-error');
                    try { textarea.focus(); } catch (e) { /* ignore */ }
                    return;
                }
                submitted = true;
                submitBtn.disabled = true;
                _sendRatingPayloadEm(rating, comment.substring(0, 500));
            });
            btnGroup.appendChild(submitBtn);

            footer.appendChild(counter);
            footer.appendChild(btnGroup);
            section.appendChild(footer);

            textarea.addEventListener('input', function () {
                var n = textarea.value.length;
                counter.textContent = n + ' / 500';
                if (isMandatory) {
                    counter.classList.remove('too-short', 'near-limit', 'valid');
                    if (n < 20) {
                        counter.classList.add('too-short');
                        submitBtn.disabled = true;
                    } else if (n < 30) {
                        counter.classList.add('near-limit');
                        submitBtn.disabled = false;
                        if (errorMsg) errorMsg.classList.remove('visible');
                        textarea.classList.remove('has-error');
                    } else {
                        counter.classList.add('valid');
                        submitBtn.disabled = false;
                        if (errorMsg) errorMsg.classList.remove('visible');
                        textarea.classList.remove('has-error');
                    }
                }
            });

            textarea.addEventListener('keydown', function (e) {
                if (e.key === 'Escape' || e.keyCode === 27) {
                    e.preventDefault();
                    if (isMandatory) {
                        dismissRatingCommentEm();
                    } else if (!submitted) {
                        submitted = true;
                        _sendRatingPayloadEm(rating, '');
                    }
                }
            });

            widget.appendChild(section);
            try { textarea.focus(); } catch (e) { /* ignore */ }
            scrollToBottom();
        }

        function dismissRatingCommentEm() {
            // V141 A.4 UX Fix 1 — dismiss popup LOW = vote ANNULE (rien envoye backend)
            var section = document.getElementById('hybride-rating-comment-section');
            if (section) section.remove();
            var stars = document.querySelectorAll('#hybride-rating-stars-em .rating-star');
            for (var i = 0; i < stars.length; i++) {
                stars[i].classList.remove('selected');
                stars[i].classList.remove('active');
            }
            if (window.LotoIA_track) LotoIA_track('rating-dismissed-popup', {module: 'euromillions'});
        }

        function _sendRatingPayloadEm(rating, comment) {
            // V141 A.4 UX Fix 1 — helper extracted, supporte comment optionnel
            var sessionId = sessionStorage.getItem('hybride_session_id')
                || ('sess_' + Date.now() + '_' + Math.random().toString(36).substr(2, 9));
            sessionStorage.setItem('hybride_session_id', sessionId);

            var hasComment = !!(comment && comment.length > 0);
            var payload = {
                source: RATING_SOURCE,
                rating: rating,
                session_id: sessionId,
                page: window.location.pathname
            };
            if (hasComment) payload.comment = comment.substring(0, 500);

            fetch('/api/rating', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            })
            .then(function (res) { return res.json(); })
            .then(function (data) {
                if (data.success) {
                    sessionStorage.setItem(RATING_STORAGE_KEY, 'true');
                    var commentSection = document.getElementById('hybride-rating-comment-section');
                    if (commentSection) commentSection.style.display = 'none';
                    var feedback = document.getElementById('hybride-rating-feedback-em');
                    var messages = {
                        5: LI.chatbot_rating_5 || 'Merci ! Tu es un vrai !',
                        4: LI.chatbot_rating_4 || 'Merci ! Content que \u00e7a te plaise !',
                        3: LI.chatbot_rating_3 || 'Merci ! On va s\u2019am\u00e9liorer !',
                        2: LI.chatbot_rating_2 || 'Merci pour ton retour !',
                        1: LI.chatbot_rating_1 || 'Merci ! Dis-nous ce qu\u2019on peut am\u00e9liorer !'
                    };
                    if (feedback) {
                        feedback.textContent = messages[rating] || LI.chatbot_rating_default || 'Merci !';
                        feedback.style.display = 'block';
                    }
                    setTimeout(function () {
                        var w = document.getElementById('hybride-rating-widget-em');
                        if (w) w.innerHTML = '<div class="rating-thanks">' + (LI.chatbot_rating_done || 'Merci pour ton avis !') + '</div>';
                    }, 3000);
                }
            })
            .catch(function (err) { /* silent — rating is non-critical */ });

            trackEvent('hybride_em_chat_rating', {
                page: detectPage(),
                rating: rating,
                message_count: messageCount,
                has_comment: hasComment
            });
            if (window.LotoIA_track) LotoIA_track('rating-submitted', {rating: rating, module: 'euromillions', has_comment: hasComment});
        }

        /* ══════════════════════════════════
           Restauration historique / accueil
           ══════════════════════════════════ */

        var savedHistory = sessionStorage.getItem(STORAGE_KEY);
        if (savedHistory) {
            try {
                chatHistory = JSON.parse(savedHistory);
                // Re-afficher toutes les bulles
                for (var i = 0; i < chatHistory.length; i++) {
                    var sender = chatHistory[i].role === 'user' ? 'user' : 'bot';
                    addMessage(chatHistory[i].content, sender);
                }
            } catch (e) {
                chatHistory = [];
                sessionStorage.removeItem(STORAGE_KEY);
            }
        }

        // Message de bienvenue uniquement si aucun historique
        if (chatHistory.length === 0) {
            addMessage(WELCOME_TEXT, 'bot');
            chatHistory.push({ role: 'assistant', content: WELCOME_TEXT });
            saveHistory();
        }

        /* ══════════════════════════════════
           Events
           ══════════════════════════════════ */

        function clearConversation() {
            trackEvent('hybride_em_chat_clear', {
                page: detectPage(),
                message_count: messageCount
            });
            chatHistory = [];
            messageCount = 0;
            sessionStorage.removeItem(STORAGE_KEY);
            messagesArea.innerHTML = '';
            addMessage(WELCOME_TEXT, 'bot');
            chatHistory.push({ role: 'assistant', content: WELCOME_TEXT });
            saveHistory();
        }

        bubble.addEventListener('click', toggle);
        closeBtn.addEventListener('click', close);
        clearBtn.addEventListener('click', clearConversation);
        sendBtn.addEventListener('click', send);

        input.addEventListener('keydown', function (e) {
            if (e.key === 'Enter' || e.keyCode === 13) {
                e.preventDefault();
                send();
            }
        });

        // Fermer avec Escape
        document.addEventListener('keydown', function (e) {
            if ((e.key === 'Escape' || e.keyCode === 27) && isOpen) {
                close();
            }
        });

        // Mobile : synchro visualViewport (clavier virtuel Android)
        var vvp = window.visualViewport;

        function adjustViewport() {
            if (!root) return;
            if (vvp) {
                root.style.setProperty('--vvp-height', vvp.height + 'px');
                root.style.top = vvp.offsetTop + 'px';
            } else {
                root.style.setProperty('--vvp-height', window.innerHeight + 'px');
                root.style.top = '0px';
            }
            if (messagesArea) {
                setTimeout(function () {
                    messagesArea.scrollTop = messagesArea.scrollHeight;
                }, 50);
            }
        }

        if (vvp) {
            vvp.addEventListener('resize', adjustViewport);
            vvp.addEventListener('scroll', adjustViewport);
        }

        input.addEventListener('focus', function () {
            setTimeout(adjustViewport, 300);
        });

        // Guard meta viewport (fallback navigateurs anciens)
        var meta = document.querySelector('meta[name="viewport"]');
        if (meta) {
            var content = meta.getAttribute('content');
            if (content.indexOf('interactive-widget') === -1) {
                meta.setAttribute('content', content + ', interactive-widget=resizes-content');
            }
        }

    }); // fin onReady
})(); // fin IIFE
