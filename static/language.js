
(function () {
    "use strict";

    const STORAGE_KEY = "docualert_language";
    const DEFAULT_LANGUAGE = "en";

    // Available languages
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

    // Create language selector
    function createLanguageSelector() {
        if (document.getElementById("docualert-language")) return;

        const box = document.createElement("div");
        box.id = "docualert-language";
        box.classList.add("notranslate");
        box.style.cssText = `
            position: fixed;
            right: 15px;
            bottom: 15px;
            z-index: 99999;
            background: white;
            padding: 10px;
            border: 1px solid #f28c28;
            border-radius: 10px;
            box-shadow: 0 2px 8px #0002;
            font-family: Arial, sans-serif;
        `;

        const label = document.createElement("label");
        label.classList.add("notranslate");

        label.textContent = "🌐 Language: ";

        label.style.fontWeight = "bold";

        const select = document.createElement("select");
        select.id = "docualert-language-select";
        select.classList.add("notranslate");

        select.style.cssText = `
            padding: 7px;
            border: 1px solid #ddd;
            border-radius: 6px;
            max-width: 180px;
        `;

        languages.forEach(function (language) {
            const option = document.createElement("option");
            option.value = language[0];
            option.classList.add("notranslate");
            option.textContent = language[1];
            select.appendChild(option);
        });

        const savedLanguage =
            localStorage.getItem(STORAGE_KEY) || DEFAULT_LANGUAGE;

        select.value = savedLanguage;

        select.addEventListener("change", function () {
            const selectedLanguage = select.value;

            localStorage.setItem(STORAGE_KEY, selectedLanguage);

            if (selectedLanguage === "en") {
                const googleSelect =
                    document.querySelector(".goog-te-combo");

                if (googleSelect) {
                    googleSelect.value = "en";
                    googleSelect.dispatchEvent(new Event("change"));
                } else {
                    location.reload();
                }
                return;
            }

            applyGoogleLanguage(selectedLanguage);
        });

        label.appendChild(select);
        box.appendChild(label);
        document.body.appendChild(box);
    }

    // Apply selected language
    function applyGoogleLanguage(language) {
        const googleSelect = document.querySelector(".goog-te-combo");

        if (googleSelect) {
            googleSelect.value = language;
            googleSelect.dispatchEvent(new Event("change"));
        }
    }

    // Initialize Google Translate
    window.googleTranslateElementInit = function () {
        new google.translate.TranslateElement({
            pageLanguage: "en",
            includedLanguages: "kn,hi,te,ta,ml,mr,bn,gu,pa,ur,es,fr,de,ar",
            autoDisplay: false
        }, "google_translate_element");

        const savedLanguage =
            localStorage.getItem(STORAGE_KEY) || DEFAULT_LANGUAGE;

        if (savedLanguage !== "en") {
            setTimeout(function () {
                applyGoogleLanguage(savedLanguage);
            }, 1000);
        }
    };

    // Load everything after page is ready
    function startLanguageSystem() {
        createLanguageSelector();

        // Hidden Google Translate element
        const hidden = document.createElement("div");
        hidden.id = "google_translate_element";
        hidden.style.display = "none";
        document.body.appendChild(hidden);

        const script = document.createElement("script");
        script.src =
            "https://translate.google.com/translate_a/element.js?cb=googleTranslateElementInit";
        script.async = true;
        document.head.appendChild(script);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", startLanguageSystem);
    } else {
        startLanguageSystem();
    }
})();
