(function () {
    "use strict";

    const STORAGE_KEY = "docualert_language";
    const CACHE_PREFIX = "docualert_tr_v1_";
    const DEFAULT_LANGUAGE = "en";
    const RTL_LANGUAGES = new Set(["ar", "ur"]);

    const languages = [
        ["en", "English"],
        ["kn", "ಕನ್ನಡ (Kannada)"],
        ["hi", "हिन्दी (Hindi)"],
        ["te", "తెలుగు (Telugu)"],
        ["ta", "தமிழ் (Tamil)"],
        ["ml", "മലയാളം (Malayalam)"],
        ["mr", "मराठी (Marathi)"],
        ["bn", "বাংলা (Bengali)"],
        ["gu", "ગુજરાતી (Gujarati)"],
        ["pa", "ਪੰਜਾਬੀ (Punjabi)"],
        ["ur", "اردو (Urdu)"],
        ["es", "Español (Spanish)"],
        ["fr", "Français (French)"],
        ["de", "Deutsch (German)"],
        ["ar", "العربية (Arabic)"]
    ];

    // Built-in instant offline dictionary for core DocuAlert UI strings.
    const DICTIONARY = {
        hi: {
            "Dashboard": "डैशबोर्ड",
            "My Documents": "मेरे दस्तावेज़",
            "Upload Documents": "दस्तावेज़ अपलोड करें",
            "Add Document": "दस्तावेज़ जोड़ें",
            "Expiry Calendar": "समाप्ति कैलेंडर",
            "Renewal History": "नवीनीकरण इतिहास",
            "AI OCR Scanner": "एआई ओसीआर स्कैनर",
            "Family Vault": "फ़ैमिली वॉल्ट",
            "Reports & Analytics": "रिपोर्ट और विश्लेषण",
            "Help & Support": "सहायता और समर्थन",
            "Feedback": "प्रतिक्रिया",
            "Admin Feedback": "एडमिन प्रतिक्रिया",
            "Logout": "लॉग आउट",
            "Welcome Back!": "वापसी पर स्वागत है!",
            "Email Address": "ईमेल पता",
            "Password": "पासवर्ड",
            "Remember me": "मुझे याद रखें",
            "Forgot Password?": "पासवर्ड भूल गए?",
            "Sign In →": "साइन इन करें →",
            "Create Account": "खाता बनाएँ",
            "Don't have an account?": "क्या आपका खाता नहीं है?",
            "Total Documents": "कुल दस्तावेज़",
            "Expiring Soon": "जल्द समाप्त होने वाले",
            "Expired Documents": "समाप्त दस्तावेज़",
            "Safe Documents": "सुरक्षित दस्तावेज़",
            "Quick Actions": "त्वरित कार्य",
            "Submit Feedback": "प्रतिक्रिया भेजें",
            "Submit Support Request": "सहायता अनुरोध भेजें",
            "Save Document": "दस्तावेज़ सहेजें"
        },
        kn: {
            "Dashboard": "ಡ್ಯಾಶ್‌ಬೋರ್ಡ್",
            "My Documents": "ನನ್ನ ದಾಖಲೆಗಳು",
            "Upload Documents": "ದಾಖಲೆಗಳನ್ನು ಅಪ್‌ಲೋಡ್ ಮಾಡಿ",
            "Add Document": "ದಾಖಲೆ ಸೇರಿಸಿ",
            "Expiry Calendar": "ಮುಕ್ತಾಯ ಕ್ಯಾಲೆಂಡರ್",
            "Renewal History": "ನವೀಕರಣ ಇತಿಹಾಸ",
            "AI OCR Scanner": "AI OCR ಸ್ಕ್ಯಾನರ್",
            "Family Vault": "ಕುಟುಂಬ ವಾಲ್ಟ್",
            "Reports & Analytics": "ವರದಿಗಳು ಮತ್ತು ವಿಶ್ಲೇಷಣೆ",
            "Help & Support": "ಸಹಾಯ ಮತ್ತು ಬೆಂಬಲ",
            "Feedback": "ಪ್ರತಿಕ್ರಿಯೆ",
            "Admin Feedback": "ನಿರ್ವಾಹಕ ಪ್ರತಿಕ್ರಿಯೆ",
            "Logout": "ಲಾಗ್ ಔಟ್",
            "Welcome Back!": "ಮರಳಿ ಸ್ವಾಗತ!",
            "Email Address": "ಇಮೇಲ್ ವಿಳಾಸ",
            "Password": "ಪಾಸ್‌ವರ್ಡ್",
            "Remember me": "ನನ್ನನ್ನು ನೆನಪಿಡಿ",
            "Forgot Password?": "ಪಾಸ್‌ವರ್ಡ್ ಮರೆತಿರಾ?",
            "Sign In →": "ಸೈನ್ ಇನ್ →",
            "Create Account": "ಖಾತೆ ತೆರೆಯಿರಿ",
            "Don't have an account?": "ಖಾತೆ ಇಲ್ಲವೇ?",
            "Total Documents": "ಒಟ್ಟು ದಾಖಲೆಗಳು",
            "Expiring Soon": "ಶೀಘ್ರದಲ್ಲೇ ಮುಕ್ತಾಯ",
            "Expired Documents": "ಮುಕ್ತಾಯವಾದ ದಾಖಲೆಗಳು",
            "Safe Documents": "ಸುರಕ್ಷಿತ ದಾಖಲೆಗಳು",
            "Quick Actions": "ತ್ವರಿತ ಕ್ರಿಯೆಗಳು",
            "Submit Feedback": "ಪ್ರತಿಕ್ರಿಯೆ ಸಲ್ಲಿಸಿ",
            "Submit Support Request": "ಬೆಂಬಲ ವಿನಂತಿ ಸಲ್ಲಿಸಿ",
            "Save Document": "ದಾಖಲೆ ಉಳಿಸಿ"
        },
        te: {
            "Dashboard": "డాష్‌బోర్డ్",
            "My Documents": "నా పత్రాలు",
            "Upload Documents": "పత్రాలను అప్‌లోడ్ చేయండి",
            "Expiry Calendar": "గడువు క్యాలెండర్",
            "Renewal History": "పునరుద్ధరణ చరిత్ర",
            "AI OCR Scanner": "AI OCR స్కానర్",
            "Family Vault": "కుటుంబ వాల్ట్",
            "Reports & Analytics": "నివేదికలు & విశ్లేషణ",
            "Help & Support": "సహాయం & మద్దతు",
            "Feedback": "అభిప్రాయం",
            "Logout": "లాగ్ అవుట్",
            "Email Address": "ఇమెయిల్ చిరునామా",
            "Password": "పాస్‌వర్డ్",
            "Remember me": "నన్ను గుర్తుంచుకో",
            "Forgot Password?": "పాస్‌వర్డ్ మర్చిపోయారా?",
            "Create Account": "ఖాతా సృష్టించండి"
        },
        ta: {
            "Dashboard": "டாஷ்போர்டு",
            "My Documents": "என் ஆவணங்கள்",
            "Upload Documents": "ஆவணங்களை பதிவேற்று",
            "Expiry Calendar": "காலாவதி நாட்காட்டி",
            "Renewal History": "புதுப்பித்தல் வரலாறு",
            "AI OCR Scanner": "AI OCR ஸ்கேனர்",
            "Family Vault": "குடும்ப பெட்டகம்",
            "Reports & Analytics": "அறிக்கைகள் & பகுப்பாய்வு",
            "Help & Support": "உதவி & ஆதரவு",
            "Feedback": "கருத்து",
            "Logout": "வெளியேறு",
            "Email Address": "மின்னஞ்சல் முகவரி",
            "Password": "கடவுச்சொல்",
            "Remember me": "என்னை நினைவில் கொள்",
            "Forgot Password?": "கடவுச்சொல் மறந்துவிட்டதா?",
            "Create Account": "கணக்கை உருவாக்கு"
        },
        mr: {
            "Dashboard": "डॅशबोर्ड",
            "My Documents": "माझी कागदपत्रे",
            "Upload Documents": "कागदपत्रे अपलोड करा",
            "Expiry Calendar": "कालबाह्यता दिनदर्शिका",
            "Renewal History": "नूतनीकरण इतिहास",
            "AI OCR Scanner": "AI OCR स्कॅनर",
            "Family Vault": "कौटुंबिक तिजोरी",
            "Reports & Analytics": "अहवाल आणि विश्लेषण",
            "Help & Support": "मदत आणि सहाय्य",
            "Feedback": "अभिप्राय",
            "Logout": "लॉग आउट",
            "Email Address": "ईमेल पत्ता",
            "Password": "पासवर्ड",
            "Remember me": "मला लक्षात ठेवा",
            "Forgot Password?": "पासवर्ड विसरलात?",
            "Create Account": "खाते तयार करा"
        },
        es: {
            "Dashboard": "Panel",
            "My Documents": "Mis documentos",
            "Upload Documents": "Subir documentos",
            "Expiry Calendar": "Calendario de vencimiento",
            "Renewal History": "Historial de renovación",
            "AI OCR Scanner": "Escáner OCR IA",
            "Family Vault": "Bóveda familiar",
            "Reports & Analytics": "Informes y análisis",
            "Help & Support": "Ayuda y soporte",
            "Feedback": "Comentarios",
            "Admin Feedback": "Comentarios de admin",
            "Logout": "Cerrar sesión",
            "Welcome Back!": "¡Bienvenido de nuevo!",
            "Email Address": "Correo electrónico",
            "Password": "Contraseña",
            "Remember me": "Recuérdame",
            "Forgot Password?": "¿Olvidaste tu contraseña?",
            "Sign In →": "Iniciar sesión →",
            "Create Account": "Crear cuenta"
        },
        fr: {
            "Dashboard": "Tableau de bord",
            "My Documents": "Mes documents",
            "Upload Documents": "Téléverser des documents",
            "Expiry Calendar": "Calendrier d'expiration",
            "Renewal History": "Historique de renouvellement",
            "AI OCR Scanner": "Scanner OCR IA",
            "Family Vault": "Coffre familial",
            "Reports & Analytics": "Rapports et analyses",
            "Help & Support": "Aide et support",
            "Feedback": "Commentaires",
            "Logout": "Déconnexion",
            "Welcome Back!": "Bon retour !",
            "Email Address": "Adresse e-mail",
            "Password": "Mot de passe",
            "Remember me": "Se souvenir de moi",
            "Forgot Password?": "Mot de passe oublié ?",
            "Sign In →": "Se connecter →",
            "Create Account": "Créer un compte"
        },
        de: {
            "Dashboard": "Dashboard",
            "My Documents": "Meine Dokumente",
            "Upload Documents": "Dokumente hochladen",
            "Expiry Calendar": "Ablaufkalender",
            "Renewal History": "Verlängerungsverlauf",
            "AI OCR Scanner": "KI-OCR-Scanner",
            "Family Vault": "Familien-Tresor",
            "Reports & Analytics": "Berichte & Analysen",
            "Help & Support": "Hilfe & Support",
            "Feedback": "Feedback",
            "Logout": "Abmelden",
            "Welcome Back!": "Willkommen zurück!",
            "Email Address": "E-Mail-Adresse",
            "Password": "Passwort",
            "Remember me": "Angemeldet bleiben",
            "Forgot Password?": "Passwort vergessen?",
            "Sign In →": "Anmelden →",
            "Create Account": "Konto erstellen"
        },
        ar: {
            "Dashboard": "لوحة التحكم",
            "My Documents": "مستنداتي",
            "Upload Documents": "رفع المستندات",
            "Expiry Calendar": "تقويم الانتهاء",
            "Renewal History": "سجل التجديد",
            "AI OCR Scanner": "ماسح OCR الذكي",
            "Family Vault": "خزنة العائلة",
            "Reports & Analytics": "التقارير والتحليلات",
            "Help & Support": "المساعدة والدعم",
            "Feedback": "التعليقات",
            "Logout": "تسجيل الخروج",
            "Welcome Back!": "مرحبًا بعودتك!",
            "Email Address": "البريد الإلكتروني",
            "Password": "كلمة المرور",
            "Remember me": "تذكرني",
            "Forgot Password?": "هل نسيت كلمة المرور؟",
            "Create Account": "إنشاء حساب"
        }
    };

    const originalNodeText = new WeakMap();
    const originalAttrText = new WeakMap();
    let activeRunId = 0;

    function getLocalCache(lang) {
        try {
            const raw = localStorage.getItem(CACHE_PREFIX + lang);
            return raw ? JSON.parse(raw) : {};
        } catch (err) {
            return {};
        }
    }

    function saveLocalCache(lang, cacheObj) {
        try {
            localStorage.setItem(CACHE_PREFIX + lang, JSON.stringify(cacheObj));
        } catch (err) {
            // Ignore storage quota errors
        }
    }

    function shouldSkipElement(el) {
        if (!el) return true;
        const tag = el.tagName;
        if (["SCRIPT", "STYLE", "NOSCRIPT", "TEXTAREA", "CODE", "PRE", "SELECT", "OPTION"].includes(tag)) {
            return true;
        }
        if (el.closest(".notranslate") || el.closest("#docualert-language")) {
            return true;
        }
        return false;
    }

    function collectTranslatableNodes() {
        const nodes = [];
        const walker = document.createTreeWalker(
            document.body,
            NodeFilter.SHOW_TEXT,
            {
                acceptNode: function (node) {
                    if (!node.parentElement || shouldSkipElement(node.parentElement)) {
                        return NodeFilter.FILTER_REJECT;
                    }
                    const raw = originalNodeText.has(node)
                        ? originalNodeText.get(node)
                        : node.nodeValue;
                    const trimmed = raw.replace(/\s+/g, " ").trim();
                    if (!trimmed || /^[\d\s\-/:.,+%()]+$/.test(trimmed)) {
                        return NodeFilter.FILTER_REJECT;
                    }
                    return NodeFilter.FILTER_ACCEPT;
                }
            }
        );

        let current;
        while ((current = walker.nextNode())) {
            if (!originalNodeText.has(current)) {
                originalNodeText.set(current, current.nodeValue);
            }
            nodes.push(current);
        }
        return nodes;
    }

    function collectTranslatableAttrs() {
        const attrs = [];
        document.querySelectorAll("input[placeholder], textarea[placeholder], [title]").forEach(function (el) {
            if (shouldSkipElement(el)) return;
            if (!originalAttrText.has(el)) {
                originalAttrText.set(el, {
                    placeholder: el.getAttribute("placeholder") || "",
                    title: el.getAttribute("title") || ""
                });
            }
            attrs.push(el);
        });
        return attrs;
    }

    function restoreEnglish() {
        document.documentElement.lang = "en";
        document.documentElement.dir = "ltr";

        collectTranslatableNodes().forEach(function (node) {
            if (originalNodeText.has(node)) {
                node.nodeValue = originalNodeText.get(node);
            }
        });

        collectTranslatableAttrs().forEach(function (el) {
            const orig = originalAttrText.get(el);
            if (!orig) return;
            if (orig.placeholder) el.setAttribute("placeholder", orig.placeholder);
            if (orig.title) el.setAttribute("title", orig.title);
        });
    }

    function applyTranslatedString(node, translated) {
        const orig = originalNodeText.get(node) || node.nodeValue;
        const leading = (orig.match(/^\s*/) || [""])[0];
        const trailing = (orig.match(/\s*$/) || [""])[0];
        node.nodeValue = leading + translated + trailing;
    }

    async function applyLanguage(lang, statusEl) {
        const runId = ++activeRunId;

        if (lang === "en") {
            restoreEnglish();
            if (statusEl) statusEl.textContent = "";
            return;
        }

        document.documentElement.lang = lang;
        document.documentElement.dir = RTL_LANGUAGES.has(lang) ? "rtl" : "ltr";

        const dict = DICTIONARY[lang] || {};
        const cache = getLocalCache(lang);
        const nodes = collectTranslatableNodes();
        const attrs = collectTranslatableAttrs();
        const missingSet = new Set();

        nodes.forEach(function (node) {
            const origTrimmed = originalNodeText.get(node).replace(/\s+/g, " ").trim();
            const translated = dict[origTrimmed] || cache[origTrimmed];
            if (translated) {
                applyTranslatedString(node, translated);
            } else if (origTrimmed.length <= 400) {
                missingSet.add(origTrimmed);
            }
        });

        attrs.forEach(function (el) {
            const orig = originalAttrText.get(el);
            if (!orig) return;
            if (orig.placeholder) {
                const tr = dict[orig.placeholder] || cache[orig.placeholder];
                if (tr) el.setAttribute("placeholder", tr);
                else if (orig.placeholder.length <= 200) missingSet.add(orig.placeholder);
            }
            if (orig.title) {
                const tr = dict[orig.title] || cache[orig.title];
                if (tr) el.setAttribute("title", tr);
                else if (orig.title.length <= 200) missingSet.add(orig.title);
            }
        });

        const missingList = Array.from(missingSet);
        if (missingList.length === 0) {
            if (statusEl) statusEl.textContent = "";
            return;
        }

        if (statusEl) statusEl.textContent = "Translating...";

        for (let i = 0; i < missingList.length; i += 25) {
            if (runId !== activeRunId) return;
            const batch = missingList.slice(i, i + 25);
            try {
                const resp = await fetch("/api/translate", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ target: lang, texts: batch })
                });
                if (!resp.ok) continue;
                const data = await resp.json();
                if (runId !== activeRunId) return;

                if (data && data.ok && data.translations) {
                    Object.assign(cache, data.translations);
                    saveLocalCache(lang, cache);

                    nodes.forEach(function (node) {
                        const origTrimmed = originalNodeText.get(node).replace(/\s+/g, " ").trim();
                        const tr = dict[origTrimmed] || cache[origTrimmed];
                        if (tr) applyTranslatedString(node, tr);
                    });

                    attrs.forEach(function (el) {
                        const orig = originalAttrText.get(el);
                        if (!orig) return;
                        if (orig.placeholder && (dict[orig.placeholder] || cache[orig.placeholder])) {
                            el.setAttribute("placeholder", dict[orig.placeholder] || cache[orig.placeholder]);
                        }
                        if (orig.title && (dict[orig.title] || cache[orig.title])) {
                            el.setAttribute("title", dict[orig.title] || cache[orig.title]);
                        }
                    });
                }
            } catch (err) {
                // Offline or network error: keep built-in dictionary translations
            }
        }

        if (runId === activeRunId && statusEl) {
            statusEl.textContent = "";
        }
    }

    function createLanguageSelector() {
        if (document.getElementById("docualert-language-select")) return null;

        const dashboardSlot = document.querySelector(".topbar .language-box");

        const wrapper = document.createElement("div");
        wrapper.id = "docualert-language";
        wrapper.className = "notranslate";

        if (!dashboardSlot) {
            wrapper.style.cssText = `
                position: fixed;
                right: 16px;
                bottom: 16px;
                z-index: 9999;
                background: #ffffff;
                padding: 8px 12px;
                border: 1.5px solid #f06432;
                border-radius: 12px;
                box-shadow: 0 4px 16px rgba(240, 100, 50, 0.16);
                font-family: Arial, sans-serif;
                display: flex;
                align-items: center;
                gap: 8px;
            `;
        } else {
            wrapper.style.cssText = `
                display: flex;
                align-items: center;
                gap: 6px;
            `;
        }

        const icon = document.createElement("span");
        icon.textContent = "🌐";
        icon.style.fontSize = "16px";

        const select = document.createElement("select");
        select.id = "docualert-language-select";
        select.className = "notranslate";
        select.setAttribute("aria-label", "Select Language");

        select.style.cssText = `
            padding: 5px 8px;
            border: 1px solid #f3d2c1;
            border-radius: 7px;
            background: #fff9f6;
            color: #333;
            font-size: 13px;
            font-weight: 600;
            cursor: pointer;
            outline: none;
            max-width: 170px;
        `;

        languages.forEach(function (language) {
            const option = document.createElement("option");
            option.value = language[0];
            option.textContent = language[1];
            select.appendChild(option);
        });

        const status = document.createElement("span");
        status.id = "docualert-translate-status";
        status.className = "notranslate";
        status.style.cssText = `
            font-size: 11px;
            color: #f06432;
            font-weight: 600;
        `;

        const savedLanguage = localStorage.getItem(STORAGE_KEY) || DEFAULT_LANGUAGE;
        select.value = savedLanguage;

        select.addEventListener("change", function () {
            const language = select.value;
            localStorage.setItem(STORAGE_KEY, language);
            applyLanguage(language, status);
        });

        wrapper.appendChild(icon);
        wrapper.appendChild(select);
        wrapper.appendChild(status);

        if (dashboardSlot) {
            dashboardSlot.innerHTML = "";
            dashboardSlot.appendChild(wrapper);
        } else {
            document.body.appendChild(wrapper);
        }

        return { select: select, status: status, savedLanguage: savedLanguage };
    }

    function startLanguageSystem() {
        const ui = createLanguageSelector();
        if (ui && ui.savedLanguage && ui.savedLanguage !== "en") {
            applyLanguage(ui.savedLanguage, ui.status);
        }
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", startLanguageSystem);
    } else {
        startLanguageSystem();
    }
})();
