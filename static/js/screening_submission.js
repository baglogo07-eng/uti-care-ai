const submissionForm = document.getElementById("screening-submission");
const submissionStatus = document.getElementById("submission-status");
const submitScreening = submissionForm.querySelector("button");

/**
 * Submit the current form once while a request is pending and navigate to
 * confirmation only after the server reports that the visit was saved.
 * @param {SubmitEvent} event Native form submission event.
 * @returns {Promise<void>}
 */
submissionForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submitScreening.disabled) return;
    submitScreening.disabled = true;
    submissionStatus.textContent = "Submitting your screening…";
    try {
        const response = await fetch(submissionForm.action, {
            method: "POST",
            body: new FormData(submissionForm)
        });
        const result = await response.json();
        if (!response.ok || !result.saved) {
            submissionStatus.textContent = result.error || "We couldn’t submit your screening. Please try again.";
            return;
        }
        window.location.assign(submissionForm.dataset.confirmation);
    } catch {
        submissionStatus.textContent = "We couldn’t submit your screening. Please try again.";
    } finally {
        submitScreening.disabled = false;
    }
});
