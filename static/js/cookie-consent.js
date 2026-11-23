(function () {
    'use strict';

    const STORAGE_KEY = 'imagister_cookie_consent';
    const COOKIE_NAME = 'imagister_cookie_consent';
    const BANNER_VERSION = 'v1.0';

    // 1. Google Consent Mode v2 default state (EEA: all non-essential signals denied by default)
    window.dataLayer = window.dataLayer || [];
    window.gtag = window.gtag || function () { window.dataLayer.push(arguments); };
    window.gtag('consent', 'default', {
        ad_storage: 'denied',
        analytics_storage: 'denied',
        ad_user_data: 'denied',
        ad_personalization: 'denied',
        wait_for_update: 500
    });

    function generateConsentId() {
        if (window.crypto && window.crypto.randomUUID) {
            return window.crypto.randomUUID();
        }
        return 'cid-' + Math.random().toString(36).slice(2) + Date.now().toString(36);
    }

    function readStoredConsent() {
        try {
            const raw = localStorage.getItem(STORAGE_KEY);
            if (!raw) return null;
            const parsed = JSON.parse(raw);
            if (parsed && parsed.version === BANNER_VERSION) return parsed;
        } catch (e) {
            return null;
        }
        return null;
    }

    function writeStoredConsent(state) {
        try {
            localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
        } catch (e) { /* ignore storage restrictions */ }
        const maxAge = 60 * 60 * 24 * 180; // 180 days
        const encoded = encodeURIComponent(JSON.stringify({
            v: state.version,
            p: state.preferences ? 1 : 0,
            s: state.statistics ? 1 : 0,
            m: state.marketing ? 1 : 0
        }));
        const secureFlag = window.location.protocol === 'https:' ? '; Secure' : '';
        document.cookie = COOKIE_NAME + '=' + encoded + '; Max-Age=' + maxAge + '; Path=/; SameSite=Lax' + secureFlag;
    }

    function applyConsentMode(state) {
        window.gtag('consent', 'update', {
            ad_storage: state.marketing ? 'granted' : 'denied',
            analytics_storage: state.statistics ? 'granted' : 'denied',
            ad_user_data: state.marketing ? 'granted' : 'denied',
            ad_personalization: state.marketing ? 'granted' : 'denied'
        });

        // Activate any deferred <script type="text/plain" data-cookie-category="...">
        document.querySelectorAll('script[type="text/plain"][data-cookie-category]').forEach(function (el) {
            const cat = el.getAttribute('data-cookie-category');
            if ((cat === 'preferences' && state.preferences) ||
                (cat === 'statistics' && state.statistics) ||
                (cat === 'marketing' && state.marketing)) {
                if (el.dataset.executed === '1') return;
                el.dataset.executed = '1';
                const newScript = document.createElement('script');
                if (el.src) {
                    newScript.src = el.src;
                    newScript.async = true;
                } else {
                    newScript.textContent = el.textContent;
                }
                document.head.appendChild(newScript);
            }
        });

        window.dispatchEvent(new CustomEvent('imagister:consent-updated', { detail: state }));
    }

    function getCsrfToken() {
        const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]*)/);
        if (match) return decodeURIComponent(match[1]);
        const meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.getAttribute('content') : '';
    }

    function logConsentToServer(state) {
        const csrf = getCsrfToken();
        fetch('/cookies/consent/', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': csrf,
                'X-Requested-With': 'XMLHttpRequest'
            },
            body: JSON.stringify({
                consent_id: state.consent_id,
                banner_version: state.version,
                preferences: !!state.preferences,
                statistics: !!state.statistics,
                marketing: !!state.marketing
            })
        }).catch(function () { /* non-blocking audit log */ });
    }

    function saveAndApply(prefs, stats, mkt) {
        const existing = readStoredConsent();
        const state = {
            consent_id: (existing && existing.consent_id) || generateConsentId(),
            version: BANNER_VERSION,
            preferences: !!prefs,
            statistics: !!stats,
            marketing: !!mkt,
            updated_at: new Date().toISOString()
        };
        writeStoredConsent(state);
        applyConsentMode(state);
        logConsentToServer(state);
        hideBanner();
        hideSettingsModal();
    }

    function hideBanner() {
        const banner = document.getElementById('cookie-consent-banner');
        if (banner) banner.classList.add('d-none');
    }

    function showBanner() {
        const banner = document.getElementById('cookie-consent-banner');
        if (banner) banner.classList.remove('d-none');
    }

    function showSettingsModal() {
        const modalEl = document.getElementById('cookieSettingsModal');
        if (!modalEl) return;
        const stored = readStoredConsent();
        document.getElementById('consent-pref').checked = !!(stored && stored.preferences);
        document.getElementById('consent-stat').checked = !!(stored && stored.statistics);
        document.getElementById('consent-mkt').checked = !!(stored && stored.marketing);

        if (window.bootstrap && window.bootstrap.Modal) {
            window.bootstrap.Modal.getOrCreateInstance(modalEl).show();
        }
    }

    function hideSettingsModal() {
        const modalEl = document.getElementById('cookieSettingsModal');
        if (!modalEl || !window.bootstrap || !window.bootstrap.Modal) return;
        const instance = window.bootstrap.Modal.getInstance(modalEl);
        if (instance) instance.hide();
    }

    document.addEventListener('DOMContentLoaded', function () {
        const stored = readStoredConsent();
        if (stored) {
            applyConsentMode(stored);
            hideBanner();
        } else {
            showBanner();
        }

        const btnAcceptAll = document.getElementById('cookie-accept-all');
        const btnRejectAll = document.getElementById('cookie-reject-all');
        const btnOpenSettings = document.getElementById('cookie-open-settings');
        const btnSavePrefs = document.getElementById('cookie-save-preferences');
        const btnModalAcceptAll = document.getElementById('cookie-modal-accept-all');
        const btnModalRejectAll = document.getElementById('cookie-modal-reject-all');

        if (btnAcceptAll) btnAcceptAll.addEventListener('click', function () { saveAndApply(true, true, true); });
        if (btnRejectAll) btnRejectAll.addEventListener('click', function () { saveAndApply(false, false, false); });
        if (btnOpenSettings) btnOpenSettings.addEventListener('click', showSettingsModal);
        if (btnModalAcceptAll) btnModalAcceptAll.addEventListener('click', function () { saveAndApply(true, true, true); });
        if (btnModalRejectAll) btnModalRejectAll.addEventListener('click', function () { saveAndApply(false, false, false); });
        if (btnSavePrefs) {
            btnSavePrefs.addEventListener('click', function () {
                const p = document.getElementById('consent-pref').checked;
                const s = document.getElementById('consent-stat').checked;
                const m = document.getElementById('consent-mkt').checked;
                saveAndApply(p, s, m);
            });
        }

        document.querySelectorAll('[data-open-cookie-settings]').forEach(function (trigger) {
            trigger.addEventListener('click', function (e) {
                e.preventDefault();
                showSettingsModal();
            });
        });
    });
})();
