"""Validate the structured drug allergy section shared by intake and review."""

ALLERGY_LABELS = {
    "known": "Known Drug Allergies",
    "nkda": "No Known Drug Allergies (NKDA)",
    "unknown": "Unknown / Not documented",
}


def read_drug_allergies(form):
    """Return an explicitly selected allergy status and up to 20 medication names."""
    status = form.get("allergy_status")
    if status not in ALLERGY_LABELS:
        raise ValueError("Select a drug allergy status.")
    medications = list(dict.fromkeys(name.strip() for name in
                                    form.get("allergy_medications", "").splitlines() if name.strip()))
    if status == "known":
        if not medications or len(medications) > 20 or any(len(name) > 150 for name in medications):
            raise ValueError("Enter 1 to 20 medication names, one per line (150 characters each).")
    else:
        medications = []
    return {"status": status, "medications": medications}
