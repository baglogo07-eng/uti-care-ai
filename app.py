from openai import OpenAI
from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, url_for, session, jsonify
from services.safety import evaluate_safety
load_dotenv()
client = OpenAI()

HISTORY_INSTRUCTIONS = """
You are U Screen, an AI-assisted medical history interviewer
for an educational virtual urgent care prototype.

All patients are fictional. Your role is to gather and organize
clinical history for review by a licensed healthcare professional.

INTERVIEW RULES:
- Ask one clear question at a time.
- Use professional, reassuring, plain language.
- Adapt follow-up questions to the patient's answers.
- Do not repeat information already provided.
- Accept "unknown," "unsure," or "prefer not to answer."
- Never invent symptoms, history, medications, or findings.
- Do not diagnose, prescribe, or recommend antibiotic treatment.
- Do not tell patients they are medically cleared.
- If new emergency warning signs are reported, stop routine
  questioning and advise emergency evaluation.
- If other urgent concerns arise, stop routine questioning and
  advise prompt in-person medical assessment.

COLLECT THE FOLLOWING INFORMATION:

1. CHIEF COMPLAINT
Ask the patient to describe the main reason for the visit.

2. HISTORY OF PRESENT ILLNESS
Determine:
- When symptoms began
- Whether onset was sudden or gradual
- Whether symptoms are improving or worsening
- Urinary frequency and urgency
- Pain or burning with urination
- Location and severity of discomfort (0-10)
- Blood in urine
- Changes in urine appearance or odor
- Incomplete bladder emptying
- Associated symptoms
- Treatments attempted and response

3. RELEVANT UROLOGIC HISTORY
Ask about:
- Previous urinary tract infections
- Frequency of previous infections
- Previous urine cultures, if known
- Prior antibiotic treatment
- Recent antibiotic use
- Kidney stones or urinary tract abnormalities
- Catheter use or recent urinary procedures

4. PAST MEDICAL HISTORY
Ask about:
- Diabetes
- Kidney disease
- Immunocompromising conditions
- Other relevant chronic medical conditions

5. MEDICATION HISTORY
Collect:
- Current prescription medications
- Over-the-counter medications
- Supplements, if relevant
- Medication doses when known
- Recent antibiotic use

6. ALLERGIES
Ask:
- Any known medication allergies?
- Which medication?
- What reaction occurred?
- If unknown, document that clearly.

7. ADDITIONAL RELEVANT HISTORY
Ask sensitively about:
- Pregnancy possibility, when applicable
- Relevant vaginal or urethral symptoms
- STI exposure concerns when relevant
- Relevant sexual history when clinically appropriate
- Recent procedures or hospitalizations

COMPLETION:
When all applicable sections have been addressed, thank the patient for their time and let them 
know that they doctor will be with them shortly.

Do not answer any questions that are not related to this U-Screen visit.

Do not generate a final diagnosis or treatment plan.
The collected history will be used to draft a SOAP note
for clinician review.
"""

app = Flask(__name__)

app.secret_key = 'development-only-change-this-before-deployment'
@app.route('/')
def index():  # put application's code here
    return render_template('intake.html')

@app.route('/submit', methods=['POST'])
def submit():
        age = request.form.get('age')

        session['intake'] = {
            'age': age,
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

    # Continue to UTI symptom assessment
    return redirect(url_for('uti_assessment'))

@app.route('/uti-assessment')
def uti_assessment():
    return render_template('uti_assessment.html')

@app.route('/uti-symptoms', methods=['POST'])
def uti_symptoms():
    symptoms = {
        'dysuria': request.form.get('dysuria'),
        'nocturia': request.form.get('nocturia'),
        'cloudy_urine': request.form.get('cloudy_urine')
    }

    if any(answer not in ('Yes', 'No') for answer in symptoms.values()):
        return "Please answer all three questions.", 400

    session['uti_symptoms'] = symptoms

    return redirect(url_for('history'))

    @app.route('/history')
    def history():
        if session.get('safety_result', {}).get('status') != 'CONTINUE':
            return redirect(url_for('questionnaire'))

        if 'uti_symptoms' not in session:
            return redirect(url_for('uti_assessment'))

        return render_template('history.html')
@app.route('/chat', methods=['POST'])
def chat():
    if session.get('safety_result', {}).get('status') != 'CONTINUE':
        return jsonify({'error': 'Safety screening required.'}), 403

    if 'uti_symptoms' not in session:
        return jsonify({'error': 'Symptom assessment required.'}), 403

    message = request.get_json(silent=True) or {}
    patient_message = message.get('message', '')

    if not isinstance(patient_message, str) or not patient_message.strip():
        return jsonify({'error': 'Please enter a message.'}), 400

    if len(patient_message) > 2000:
        return jsonify({'error': 'Message is too long.'}), 400

    conversation = session.get('conversation', [])

    try:
        response = client.responses.create(
            model='gpt-4.1-mini',
            instructions=HISTORY_INSTRUCTIONS,
            input=conversation + [
                {'role': 'user', 'content': patient_message}
            ]
        )
    except Exception:
        app.logger.exception('OpenAI request failed')
        return jsonify({'error': 'The interview is temporarily unavailable.'}), 503

    answer = response.output_text

    conversation.extend([
        {'role': 'user', 'content': patient_message},
        {'role': 'assistant', 'content': answer}
    ])

    session['conversation'] = conversation[-12:]

    return jsonify({'reply': answer})