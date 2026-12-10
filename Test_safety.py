"""Print a fictional example of the emergency outcome taking precedence over urgent flags."""

from services.safety import evaluate_safety

# Fictional patient reporting fever and flank pain.
patient_answers = {
    "fever": "Yes",
    "flank_pain": "Yes",
    "vomiting": "No",
    "retention": "No",
    "pelvic_pain": "No",
    "blood_urine": "No",
    "pregnancy": "No",
    "recent_uti": "No",
    "kidney_catheter": "No",
    "immune_system": "No",
    "genital_symptoms": "No",
    "confusion": "Yes",
    "collapse": "No",
    "breathing_difficulty": "No",
}

result = evaluate_safety(patient_answers)

print(result)
