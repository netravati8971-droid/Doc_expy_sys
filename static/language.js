
(function () {
    "use strict";

    const STORAGE_KEY = "docualert_language";
    const DEFAULT_LANGUAGE = "en";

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

    function applyGoogleLanguage(language) {
        let attempts = 0;

        const timer = setInterval(function () {
            const googleSelect =
                document.querySelector(".goog-te-combo");

            if (googleSelect) {
                clearInterval(timer);
                googleSelect.value = language;
                googleSelect.dispatchEvent(
                    new Event("change")
                );
            }

            attempts++;

            if (attempts >= 30) {
                clearInterval(timer);
                console.log("Google Translate is not ready.");
            }
        }, 500);
    }


    function createLanguageSelector() {
        if (window.location.pathname === "/dashboard") return;
        if (document.getElementById("docualert-language")) return;

        const box = document.createElement("div");
        box.id = "docualert-language";
        box.className = "notranslate";

        box.style.cssText = `
            position: fixed;
            right: 15px;
            bottom: 15px;
            z-index: 999999;
            background: white;
            padding: 10px;
            border: 1px solid #f28c28;
            border-radius: 10px;
            box-shadow: 0 2px 8px #0002;
            font-family: Arial, sans-serif;
        `;

        const label = document.createElement("label");
        label.textContent = "🌐 Language: ";
        label.style.fontWeight = "bold";

        const select = document.createElement("select");
        select.id = "docualert-language-select";
        select.className = "notranslate";

        select.style.cssText = `
            padding: 7px;
            border: 1px solid #ddd;
            border-radius: 6px;
            max-width: 180px;
        `;

        languages.forEach(function (language) {
            const option = document.createElement("option");
            option.value = language[0];
            option.textContent = language[1];
            select.appendChild(option);
        });

        const savedLanguage =
            localStorage.getItem(STORAGE_KEY) || DEFAULT_LANGUAGE;

        select.value = savedLanguage;

        select.addEventListener("change", function () {
            const language = select.value;

            localStorage.setItem(STORAGE_KEY, language);

            if (language === "en") {
                location.reload();
            } else {
                applyGoogleLanguage(language);
            }
        });

        label.appendChild(select);
        box.appendChild(label);
        document.body.appendChild(box);
    }

    window.googleTranslateElementInit = function () {
        new google.translate.TranslateElement({
            pageLanguage: "en",
            includedLanguages:
                "kn,hi,te,ta,ml,mr,bn,gu,pa,ur,es,fr,de,ar",
            autoDisplay: false
        }, "google_translate_element");

        const savedLanguage =
            localStorage.getItem(STORAGE_KEY) || DEFAULT_LANGUAGE;

        if (savedLanguage !== "en") {
            applyGoogleLanguage(savedLanguage);
        }
    };

    function startLanguageSystem() {
        createLanguageSelector();

        if (!document.getElementById("google_translate_element")) {
            const hidden = document.createElement("div");
            hidden.id = "google_translate_element";
            hidden.style.display = "none";
            document.body.appendChild(hidden);
        }

        if (!document.getElementById("google-translate-script")) {
            const script = document.createElement("script");
            script.id = "google-translate-script";
            script.src =
                "https://translate.google.com/translate_a/element.js?cb=googleTranslateElementInit";
            script.async = true;
            document.head.appendChild(script);
        }
    }

    if (document.readyState === "loading") {
        document.addEventListener(
            "DOMContentLoaded",
            startLanguageSystem
        );
    } else {
        startLanguageSystem();
    }
})();
