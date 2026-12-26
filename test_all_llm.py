import os
import json
import time
import urllib.request
import urllib.error
from pathlib import Path

# ==================================================
# LOAD ENVIRONMENT
# ==================================================

env_path = Path(".env")

if not env_path.exists():
    print("ERROR: .env not found!")
    raise SystemExit(1)

for line in env_path.read_text(encoding="utf-8-sig").splitlines():
    if "=" in line and not line.strip().startswith("#"):
        k, v = line.split("=", 1)
        os.environ[k.strip()] = v.strip().strip('"').strip("'")

PROMPT = "Reply with exactly: API WORKS"

results = []

def send_request(url, headers, payload):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "User-Agent": "FinancialRAG/1.0",
            "Accept": "application/json",
            "Content-Type": "application/json",
            **headers
        },
        method="POST"
    )

    with urllib.request.urlopen(req, timeout=90) as response:
        return json.loads(response.read().decode("utf-8"))

def report(provider, model, start, answer):
    elapsed = time.perf_counter() - start

    print("STATUS : SUCCESS")
    print("MODEL  :", model)
    print(f"TIME   : {elapsed:.2f} seconds")
    print("ANSWER :", str(answer)[:200])

    results.append((provider, model, "SUCCESS", elapsed))

def failure(provider, model, error):
    print("STATUS : FAILED")
    print("MODEL  :", model)
    if isinstance(error, urllib.error.HTTPError):
        print("HTTP   :", error.code)
        print("ERROR  :", error.read().decode("utf-8", errors="replace")[:500])
    else:
        print("ERROR  :", str(error)[:500])

    results.append((provider, model, "FAILED", 0))

# ==================================================
# GOOGLE AI STUDIO
# ==================================================

def test_google():
    provider = "Google AI Studio"
    model = "gemini-flash-lite-latest"
    key = os.getenv("GOOGLE_API_KEY")

    print(f"\n[GOOGLE] Testing {model}")

    if not key:
        failure(provider, model, "GOOGLE_API_KEY missing")
        return

    start = time.perf_counter()

    try:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={key}"
        )

        data = send_request(
            url,
            {},
            {
                "contents": [
                    {"parts": [{"text": PROMPT}]}
                ],
                "generationConfig": {"maxOutputTokens": 30}
            }
        )

        answer = data["candidates"][0]["content"]["parts"][0]["text"]
        report(provider, model, start, answer)

    except Exception as e:
        failure(provider, model, e)

# ==================================================
# COHERE
# ==================================================

def test_cohere():
    provider = "Cohere"
    model = "command-a-03-2025"
    key = os.getenv("COHERE_API_KEY")

    print(f"\n[COHERE] Testing {model}")

    if not key:
        failure(provider, model, "COHERE_API_KEY missing")
        return

    start = time.perf_counter()

    try:
        data = send_request(
            "https://api.cohere.com/v2/chat",
            {"Authorization": f"Bearer {key}"},
            {
                "model": model,
                "messages": [
                    {"role": "user", "content": PROMPT}
                ],
                "max_tokens": 40
            }
        )

        answer = " ".join(
            item.get("text", "")
            for item in data["message"]["content"]
            if item.get("type") == "text"
        )

        report(provider, model, start, answer)

    except Exception as e:
        failure(provider, model, e)

# ==================================================
# GROQ
# ==================================================

def test_groq(model):
    provider = "Groq"
    key = os.getenv("GROQ_API_KEY")

    print(f"\n[GROQ] Testing {model}")

    if not key:
        failure(provider, model, "GROQ_API_KEY missing")
        return

    start = time.perf_counter()

    try:
        data = send_request(
            "https://api.groq.com/openai/v1/chat/completions",
            {"Authorization": f"Bearer {key}"},
            {
                "model": model,
                "messages": [
                    {"role": "user", "content": PROMPT}
                ],
                "max_tokens": 50,
                "temperature": 0
            }
        )

        answer = data["choices"][0]["message"]["content"]
        report(provider, model, start, answer)

    except Exception as e:
        failure(provider, model, e)

# ==================================================
# RUN ALL TESTS
# ==================================================

print("\n" + "=" * 65)
print("       FINANCIAL RAG - MULTI PROVIDER TEST")
print("=" * 65)

test_google()
test_cohere()

groq_models = [
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b"
]

for model in groq_models:
    test_groq(model)

# ==================================================
# FINAL SUMMARY
# ==================================================

print("\n" + "=" * 65)
print("                    FINAL SUMMARY")
print("=" * 65)

for provider, model, status, elapsed in results:
    timing = f"{elapsed:.2f}s" if elapsed else "-"
    print(f"{provider:18} | {model:30} | {status:8} | {timing}")

successful = sum(1 for r in results if r[2] == "SUCCESS")

print("-" * 65)
print(f"WORKING MODELS: {successful}/{len(results)}")
print("=" * 65)
