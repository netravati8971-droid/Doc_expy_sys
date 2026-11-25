
(function () {
    // Create the language selector
    const box = document.createElement("div");
    box.id = "docualert-language";
    box.style.cssText = `
        position: fixed;
        right: 15px;
        bottom: 15px;
        z-index: 99999;
        background: white;
        padding: 8px;
        border: 1px solid #f28c28;
        border-radius: 8px;
        box-shadow: 0 2px 8px #0002;
    `;

    document.body.appendChild(box);

    // Initialize Google Translate
    window.googleTranslateElementInit = function () {
        new google.translate.TranslateElement({
            pageLanguage: "en",
            includedLanguages: "kn,hi,te,ta,ml,mr,bn,gu,pa,ur,es,fr,de,ar",
            autoDisplay: false
        }, "docualert-language");
    };

    // Load translation service
    const script = document.createElement("script");
    script.src =
        "https://translate.google.com/translate_a/element.js?cb=googleTranslateElementInit";
    script.async = true;
    document.head.appendChild(script);
})();
