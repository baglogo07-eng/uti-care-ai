from flask import Flask, render_template, request

app = Flask(__name__)


@app.route('/')
def index():  # put application's code here
    return render_template('intake.html')

@app.route('/submit', methods=['POST'])
def submit():
        age = request.form.get('age')
        symptoms = request.form.get('symptoms')

        return render_template(
            'results.html',
            age=age,
            symptoms=symptoms
        )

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
        'severe_illness'
    ]

    answers = {
        question: request.form.get(question)
        for question in questions
    }

    if any(answer not in ('Yes', 'No', 'Not sure')
           for answer in answers.values()):
        return 'Please answer every question.', 400

    # Temporary display for development only.
    return render_template(
        'screening_results.html',
        answers=answers
    )

if __name__ == '__main__':
    app.run(debug=True)