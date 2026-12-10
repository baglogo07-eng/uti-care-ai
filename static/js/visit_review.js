const fillSoapBlanks = document.getElementById("fill-soap-blanks");

if (fillSoapBlanks) {
    /** @returns {void} Copy AI text into empty editor fields without overwriting clinician edits. */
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

const rxFields = document.getElementById("simulated-rx-fields");
if (rxFields) {
    const decision = document.getElementById("visit-decision");
    const search = document.getElementById("medication-search");
    const catalog = document.getElementById("medication-catalog");
    const medicationName = document.getElementById("rx-item");
    const choices = Array.from(catalog.options).slice(1);
    /** @returns {void} Enable and require prescription inputs only for the simulated prescription decision. */
    const syncPrescriptionFields = () => {
        const enabled = decision.value === "simulated_prescription";
        rxFields.hidden = !enabled;
        rxFields.disabled = !enabled;
        for (const field of rxFields.querySelectorAll("[name]")) field.required = enabled;
    };
    decision.addEventListener("change", syncPrescriptionFields);
    syncPrescriptionFields();

    /** @returns {void} Filter the medication picker while retaining the manual-entry option. */
    search.addEventListener("input", () => {
        const query = search.value.trim().toLowerCase();
        const matches = choices.filter(option => option.value === "other" || option.text.toLowerCase().includes(query));
        catalog.replaceChildren(catalog.options[0], ...matches);
        catalog.value = "";
    });
    /** @returns {void} Copy the selected name or focus the field for manual entry. */
    catalog.addEventListener("change", () => {
        if (!catalog.value) return;
        medicationName.value = catalog.value === "other" ? "" : catalog.value;
        if (catalog.value === "other") medicationName.focus();
    });
}
