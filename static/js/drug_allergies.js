// The server also validates the status and medication names.
const allergyStatus = document.getElementById("allergy-status");
const medicationFields = document.getElementById("allergy-medication-fields");
const medicationNames = document.getElementById("allergy-medications");

function syncAllergyFields() {
    const known = allergyStatus.value === "known";
    medicationFields.hidden = !known;
    medicationNames.disabled = !known;
    medicationNames.required = known;
}
if (allergyStatus) {
    allergyStatus.addEventListener("change", syncAllergyFields);
    syncAllergyFields();
}
