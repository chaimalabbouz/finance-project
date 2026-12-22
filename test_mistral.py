import os
from mistralai.client import Mistral

api_key = os.getenv("MISTRAL_API_KEY")

if not api_key:
    raise RuntimeError("MISTRAL_API_KEY introuvable dans .env")

client = Mistral(api_key=api_key)

response = client.chat.complete(
    model="mistral-small-latest",
    messages=[
        {
            "role": "user",
            "content": "Réponds exactement : Mistral fonctionne correctement !"
        }
    ]
)

print("\nRESULTAT :")
print(response.choices[0].message.content)
