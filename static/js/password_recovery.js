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
    form.addEventListener("input", () => {
        const passwordTooLong = maxBytes > 0 && new TextEncoder().encode(password.value).length > maxBytes;
        password.setCustomValidity(passwordTooLong ? "Use a password of no more than 72 bytes." : "");
        confirmation.setCustomValidity(
            confirmation.value === password.value ? "" : "The passwords must match."
        );
    });
    form.addEventListener("formdata", (event) => {
        event.formData.set("token_hash", tokenHash);
    });
    message.hidden = true;
    form.hidden = false;
})();
