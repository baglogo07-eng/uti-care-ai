/**
 * Initialize the reset form using a recovery hash from the URL fragment.
 * Remove the fragment from history and hold the hash in the closure until submit.
 * @returns {void}
 */
(() => {
    const fragment = new URLSearchParams(window.location.hash.slice(1));
    const tokenHash = fragment.get("token_hash");
    window.history.replaceState(null, "", window.location.pathname);

    const message = document.getElementById("recovery-message");
    if (!tokenHash || tokenHash.length > 512) {
        message.textContent = "This recovery link is invalid or expired, or has already been used. Request a new link.";
        return;
    }

    const form = document.getElementById("recovery-form");
    const password = document.getElementById("password");
    const confirmation = document.getElementById("confirm-password");
    const maxBytes = Number(form.dataset.passwordMaxBytes);
    /** @returns {void} Set browser validity hints for password length and matching. */
    form.addEventListener("input", () => {
        const passwordTooLong = maxBytes > 0 && new TextEncoder().encode(password.value).length > maxBytes;
        password.setCustomValidity(passwordTooLong ? "Use a password of no more than 72 bytes." : "");
        confirmation.setCustomValidity(
            confirmation.value === password.value ? "" : "The passwords must match."
        );
    });
    /**
     * Attach the recovery hash only when the browser builds the POST body.
     * @param {FormDataEvent} event Browser request-body event.
     * @returns {void}
     */
    form.addEventListener("formdata", (event) => {
        event.formData.set("token_hash", tokenHash);
    });
    message.hidden = true;
    form.hidden = false;
})();
