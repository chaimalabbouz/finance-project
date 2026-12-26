import os
import json
import time
import urllib.request
import urllib.error
from pathlib import Path
from urllib.parse import urlencode

# Load .env without requiring python-dotenv
env_file = Path(".env")

if not env_file.exists():
    print("ERROR: .env file not found!")
    raise SystemExit(1)

for line in env_file.read_text(encoding="utf-8-sig").splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)

PROMPT = "Reply with exactly: API WORKS"

def request_json(url, method="GET", headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, headers=headers or {}, method=method
    )
    with urllib.request.urlopen(req, timeout=45) as response:
        return json.loads(response.read().decode())

def show(provider, model, start, answer):
    elapsed = time.perf_counter() - start
    print(f"  STATUS : SUCCESS")
    print(f"  MODEL  : {model}")
    print(f"  TIME   : {elapsed:.2f} seconds")
    print(f"  ANSWER : {answer[:180]}")
    print()

def fail(provider, error):
    print(f"  STATUS : FAILED")
    print(f"  ERROR  : {error}")
    print()

def test_gemini():
    key = os.getenv("GOOGLE_API_KEY")
    if not key:
        return fail("Google", "GOOGLE_API_KEY missing")

    start = time.perf_counter()
    try:
        url = "https://generativelanguage.googleapis.com/v1beta/models?" + urlencode({"key": key})
        result = request_json(url)
        models = [
            m for m in result.get("models", [])
            if "generateContent" in m.get("supportedGenerationMethods", [])
        ]
        models.sort(key=lambda m: (
            "flash" not in m.get("name", "").lower(),
            "pro" in m.get("name", "").lower()
        ))
        if not models:
            raise Exception("No model supporting generateContent found")

        last_error = None
        for item in models:
            model = item["name"].replace("models/", "")
            try:
                result = request_json(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}",
                    method="POST",
                    headers={"Content-Type": "application/json"},
                    body={
                        "contents": [{"parts": [{"text": PROMPT}]}],
                        "generationConfig": {"maxOutputTokens": 30}
                    }
                )
                answer = result["candidates"][0]["content"]["parts"][0]["text"]
                return show("Google", model, start, answer)
            except Exception as e:
                last_error = e
        raise Exception(str(last_error))
    except Exception as e:
        fail("Google AI Studio", e)

def test_openai_compatible(provider, env_key, base_url, preferred):
    key = os.getenv(env_key)
    if not key:
        return fail(provider, f"{env_key} missing")

    start = time.perf_counter()
    headers = {"Authorization": f"Bearer {key}"}

    try:
        result = request_json(base_url + "/models", headers=headers)
        models = result.get("data", [])
        ids = [m.get("id") for m in models if m.get("id")]

        if preferred in ids:
            candidates = [preferred] + [m for m in ids if m != preferred]
        else:
            candidates = [m for m in ids if any(
                word in m.lower() for word in
                ["llama", "qwen", "mistral", "ministral", "gemma"]
            )]

        if not candidates:
            raise Exception("No suitable model found in model list")

        last_error = None
        for model in candidates[:8]:
            try:
                result = request_json(
                    base_url + "/chat/completions",
                    method="POST",
                    headers={**headers, "Content-Type": "application/json"},
                    body={
                        "model": model,
                        "messages": [{"role": "user", "content": PROMPT}],
                        "max_tokens": 40,
                        "temperature": 0
                    }
                )
                answer = result["choices"][0]["message"]["content"]
                return show(provider, model, start, answer)
            except Exception as e:
                last_error = e
        raise Exception(str(last_error))
    except Exception as e:
        fail(provider, e)

def test_cohere():
    key = os.getenv("COHERE_API_KEY")
    if not key:
        return fail("Cohere", "COHERE_API_KEY missing")

    start = time.perf_counter()
    headers = {"Authorization": f"Bearer {key}"}

    try:
        url = "https://api.cohere.com/v1/models?endpoint=chat&page_size=100"
        result = request_json(url, headers=headers)
        models = result.get("models", [])

        candidates = [
            m.get("name") for m in models
            if m.get("name") and not m.get("is_deprecated", False)
        ]

        preferred = [
            "command-a-03-2025",
            "command-r7b-12-2024",
            "command-r-08-2024"
        ]

        candidates.sort(key=lambda m: (
            m not in preferred,
            preferred.index(m) if m in preferred else 99
        ))

        if not candidates:
            raise Exception("No available chat model found")

        last_error = None
        for model in candidates:
            try:
                result = request_json(
                    "https://api.cohere.com/v2/chat",
                    method="POST",
                    headers={**headers, "Content-Type": "application/json"},
                    body={
                        "model": model,
                        "messages": [{"role": "user", "content": PROMPT}],
                        "max_tokens": 40
                    }
                )
                answer = " ".join(
                    item.get("text", "")
                    for item in result["message"]["content"]
                    if item.get("type") == "text"
                )
                if not answer:
                    raise Exception("No text returned")
                return show("Cohere", model, start, answer)
            except Exception as e:
                last_error = e
        raise Exception(str(last_error))
    except Exception as e:
        fail("Cohere", e)

print("=" * 55)
print("       FINANCIAL RAG - LLM API TEST")
print("=" * 55)

print("\n[1/4] GOOGLE AI STUDIO")
test_gemini()

print("[2/4] GROQ")
test_openai_compatible(
    "Groq", "GROQ_API_KEY",
    "https://api.groq.com/openai/v1",
    "llama-3.3-70b-versatile"
)

print("[3/4] MISTRAL")
test_openai_compatible(
    "Mistral", "MISTRAL_API_KEY",
    "https://api.mistral.ai/v1",
    "mistral-small-latest"
)

print("[4/4] COHERE")
test_cohere()

print("=" * 55)
print("                  TEST FINISHED")
print("=" * 55)
