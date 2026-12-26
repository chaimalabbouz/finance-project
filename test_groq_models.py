import os
import json
import time
import urllib.request
import urllib.error
from pathlib import Path

# Load .env from project root
env_path = Path(".env")

if not env_path.exists():
    print("ERROR: .env not found in project root")
    raise SystemExit(1)

for line in env_path.read_text(encoding="utf-8-sig").splitlines():
    if "=" in line and not line.strip().startswith("#"):
        k, v = line.split("=", 1)
        if k.strip() == "GROQ_API_KEY":
            os.environ["GROQ_API_KEY"] = v.strip().strip('"').strip("'")

key = os.getenv("GROQ_API_KEY")

if not key:
    print("ERROR: GROQ_API_KEY missing")
    raise SystemExit(1)

MODELS = [
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
]

print("=" * 60)
print("       GROQ - FINAL MODEL GENERATION TEST")
print("=" * 60)

for model in MODELS:
    print(f"\nTESTING: {model}")
    start = time.perf_counter()

    payload = {
        "model": model,
        "messages": [
            {"role": "user", "content": "Reply with exactly: MODEL WORKS"}
        ],
        "max_tokens": 50,
        "temperature": 0
    }

    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "FinancialRAG/1.0",
            "Accept": "application/json"
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(req, timeout=90) as response:
            result = json.loads(response.read().decode())
            elapsed = time.perf_counter() - start
            answer = result["choices"][0]["message"]["content"]

            print("STATUS :", "SUCCESS")
            print(f"TIME   : {elapsed:.2f} seconds")
            print("ANSWER :", answer)

    except urllib.error.HTTPError as e:
        print("STATUS : FAILED")
        print("HTTP   :", e.code)
        print("ERROR  :", e.read().decode("utf-8", errors="replace"))

    except Exception as e:
        print("STATUS : FAILED")
        print("ERROR  :", str(e))

print("\nTEST FINISHED")
