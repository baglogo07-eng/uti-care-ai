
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
    """
    Evaluate structured safety answers.

    Returns a status and the question IDs that caused it.
    These are provisional rules for fictional patients.
    """

    emergency = []
    urgent = []

    all_questions =  EMERGENCY_FLAGS | URGENT_FLAGS


# require a yes or no for every safety question.
    for question in all_questions:
        if answers.get(question) not in ("Yes", "No"):
            raise ValueError(
                f"Missing or invalid safety answer: {question}"
            )
# Check each patient's answers.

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
