"""Evaluate the prototype’s structured safety questionnaire."""

# These question IDs must match the IDs in app.py.

EMERGENCY_FLAGS = {
    "confusion",
    "collapse",
    "breathing_difficulty",
}

URGENT_FLAGS = {
    "fever",
    "flank_pain",
    "vomiting",
    "retention",
    "pelvic_pain",
}


def evaluate_safety(answers):
    """Return the safety status and sorted warning IDs for a Yes/No answer mapping.

    Raise ValueError if a required answer is missing or invalid. Emergency flags
    take priority over urgent flags. The function performs no I/O.
    """

    emergency = []
    urgent = []

    all_questions =  EMERGENCY_FLAGS | URGENT_FLAGS


    # Require complete answers before deriving any safety outcome.
    for question in all_questions:
        if answers.get(question) not in ("Yes", "No"):
            raise ValueError(
                f"Missing or invalid safety answer: {question}"
            )
    # Collect the triggering IDs separately so the caller can inspect both groups.

    for question in all_questions:
        if answers[question] == "Yes":
            if question in EMERGENCY_FLAGS:
                emergency.append(question)
            elif question in URGENT_FLAGS:
                urgent.append(question)

    # Always prioritize the most serious result.
    if emergency:
        status = "EMERGENCY"
    elif urgent:
        status = "URGENT"
    else:
        status = "CONTINUE"

    return {
        "status": status,
        "emergency_flags": sorted(emergency),
        "urgent_flags": sorted(urgent)
    }
