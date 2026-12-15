from fastapi import FastAPI

app = FastAPI(
    title="FinGraph Intelligence API",
    description="Financial Research and Intelligence Platform",
    version="0.1.0",
)


@app.get("/health", tags=["Health"])
async def health_check():
    return {
        "status": "healthy",
        "application": "FinGraph Intelligence",
        "version": "0.1.0",
    }