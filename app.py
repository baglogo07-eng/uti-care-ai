from flask import Flask, render_template, request, redirect, url_for, session
from services.safety import evaluate_safety

app = Flask(__name__)

app.secret_key = 'development-only-change-this-before-deployment'
@app.route('/')
def index():  # put application's code here
    return render_template('intake.html')

@app.route('/submit', methods=['POST'])
def submit():
        age = request.form.get('age')
        symptoms = request.form.get('symptoms')


        if not age or not symptoms:
                return 'Please complete all fields.', 400

        session['intake'] = {
            'age': age,
            'symptoms': symptoms
        }

        return redirect(url_for('questionnaire'))

@app.route('/questionnaire')
def questionnaire():
    return render_template('questionnaire.html')

@app.route('/screening', methods=['POST'])
def screening():
    questions = [
        'confusion',
        'collapse',
        'breathing_difficulty',
        'fever',
        'flank_pain',
        'vomiting',
        'retention',
        'pelvic_pain'
    ]

    answers = {
        question: request.form.get(question)
        for question in questions
    }

    if any(answer not in ('Yes', 'No') for answer in answers.values()):
        return 'Please answer every safety question.', 400

    # Run the safety screening
    safety_result = evaluate_safety(answers)

    # Save the answers and result
    session['screening'] = answers
    session['safety_result'] = safety_result

    # Route flagged patients
    if safety_result['status'] in ('EMERGENCY', 'URGENT'):
        return render_template(
            'safety_result.html',
            safety=safety_result
        )

    # Temporary result page for patients who can continue
    patient_record = {
        'intake': session.get('intake', {}),
        'screening': session['screening']
    }

    return render_template(
        'screening_results.html',
        answers=answers,
        patient=patient_record
    )
