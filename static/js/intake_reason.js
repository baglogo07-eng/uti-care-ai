// Unsupported pathways can submit the selection without collecting demographics.
const reason = document.getElementById("visit-reason");
const unavailable = document.getElementById("unavailable-pathway");
const demographics = document.getElementById("intake-demographics");

function showSelectedPathway() {
    const supported = reason.value === "uti";
    demographics.hidden = !supported;
    demographics.disabled = !supported;
    unavailable.hidden = supported;
}
reason.addEventListener("change", showSelectedPathway);
showSelectedPathway();
