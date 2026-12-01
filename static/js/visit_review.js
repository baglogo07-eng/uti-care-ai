const fillSoapBlanks = document.getElementById("fill-soap-blanks");

if (fillSoapBlanks) {
    fillSoapBlanks.addEventListener("click", () => {
        const original = document.getElementById("soap-prefill");
        const form = document.getElementById("soap-review-form");
        const status = document.getElementById("soap-prefill-status");
        let filled = 0;
        for (const source of original.content.querySelectorAll("[data-soap-field]")) {
            const field = form.elements.namedItem(source.dataset.soapField);
            if (!field.value.trim() && source.textContent.trim()) {
                field.value = source.textContent;
                filled += 1;
            }
        }
        status.textContent = filled
            ? "Empty SOAP fields filled. Review the imported text before saving."
            : "There are no empty SOAP fields with draft text to import.";
    });
}
