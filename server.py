from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .providers import ProfileLookupError, default_registry

load_dotenv(Path(__file__).parent / ".env")

app = FastAPI()
registry = default_registry()

origins = [
    "http://localhost:3000"
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*']
)

@app.get('/healthz')
def healthz():
    return {"status": "ok"}


@app.get('/readyz')
def readyz():
    providers = registry.status()
    if not any(provider["configured"] for provider in providers.values()):
        issues = " ".join(provider["issue"] for provider in providers.values())
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": f"Profile inspection is not configured: {issues}", "providers": providers},
        )
    return {"status": "ready", "providers": providers}


@app.get('/focus')
def find_profile(url: str):
    try:
        return registry.lookup(url)
    except ProfileLookupError as exc:
        raise HTTPException(status_code=exc.http_status, detail=str(exc)) from exc
