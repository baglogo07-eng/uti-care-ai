from flask import Flask, render_template, request, redirect, url_for, session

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
        'fever',
        'flank_pain',
        'vomiting',
        'pregnancy',
        'retention',
        'severe_illness',
        'blood_urine',
        'pelvic_pain',
        'recent_uti',
        'kidney_catheter',
        'immune_system',
        'genital_symptoms'
    ]

    answers = {
        question: request.form.get(question)
        for question in questions
    }

    if any(answer not in ('Yes', 'No', 'Not sure')
           for answer in answers.values()):
        return 'Please answer every question.', 400

    # Temporary display for development only.

    session['screening'] = answers

    patient_record = {
        'intake': session.get('intake', {}),
        'screening': session['screening']
    }

    return render_template(
        'screening_results.html',
        answers=answers,
        patient=patient_record
    )



if __name__ == '__main__':
    app.run(debug=True)