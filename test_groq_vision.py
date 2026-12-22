import os
import sys
import time
import base64
import mimetypes
from pathlib import Path
from groq import Groq

MODEL = "qwen/qwen3.8-27b"

if len(sys.argv) < 2:
    print("Usage: python test_groq_vision.py chemin_image")
    sys.exit(1)

image_path = Path(sys.argv[1])

if not image_path.is_file():
    raise FileNotFoundError(f"Image introuvable : {image_path}")

if image_path.stat().st_size > 14 * 1024 * 1024:
    raise ValueError("Choisis une image de moins de 14 MB.")

api_key = os.getenv("GROQ_API_KEY")

if not api_key:
    raise RuntimeError("GROQ_API_KEY introuvable.")

mime_type, _ = mimetypes.guess_type(str(image_path))

if not mime_type or not mime_type.startswith("image/"):
    raise ValueError("Format d'image non reconnu.")

with open(image_path, "rb") as f:
    image_base64 = base64.b64encode(f.read()).decode("utf-8")

image_url = f"data:{mime_type};base64,{image_base64}"

client = Groq(api_key=api_key)

print(f"Model: {MODEL}")
print(f"Image: {image_path.name}")
print("Envoi de l'image à Groq...")

start = time.perf_counter()

response = client.chat.completions.create(
    model=MODEL,
    messages=[
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": (
                        "Analyse cette image avec précision. "
                        "Décris les objets, les éléments visibles, "
                        "les textes et les informations importantes. "
                        "Si c'est un graphique, identifie les axes, "
                        "les séries, les tendances et les valeurs "
                        "uniquement lorsqu'elles sont lisibles. "
                        "N'invente aucune information."
                    )
                },
                {
                    "type": "image_url",
                    "image_url": {
                        "url": image_url
                    }
                }
            ]
        }
    ],
    max_completion_tokens=1024
)

elapsed = time.perf_counter() - start

print("\n" + "=" * 60)
print("ANALYSE DE L'IMAGE")
print("=" * 60)

print(response.choices[0].message.content)

print("\n" + "=" * 60)
print(f"Temps d'exécution : {elapsed:.2f} secondes")

if response.usage:
    print(f"Tokens utilisés : {response.usage.total_tokens}")

print("TEST TERMINE")
