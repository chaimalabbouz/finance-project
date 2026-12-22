from groq import Groq

client = Groq()

print("Connexion à Groq...")

models = client.models.list()
model_ids = [model.id for model in models.data]

target = "qwen/qwen3.8-27b"

print("\nConnexion API : OK")
print("Modèle VLM disponible :", target in model_ids)

if target in model_ids:
    print("Model ID :", target)
else:
    print("Modèle absent de la liste des modèles accessibles.")
