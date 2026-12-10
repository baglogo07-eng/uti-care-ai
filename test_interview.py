"""Manual OpenAI connectivity smoke script. Importing it sends a fictional prompt."""

from openai import OpenAI
from dotenv import load_dotenv

# Load your API key from the .env file
load_dotenv()

# Create the OpenAI client
client = OpenAI()

# Send a test message to OpenAI
response = client.responses.create(
    model="gpt-4.1-mini",
    input=(
        "You are a friendly virtual medical intake assistant. "
        "Greet a fictional patient and ask one opening question "
        "about their urinary symptoms."
    )
)

# Display the AI's response
print(response.output_text)