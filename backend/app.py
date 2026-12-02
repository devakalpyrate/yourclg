from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.auth import router as auth_router
from backend.config import ALLOWED_ORIGINS, BASE_DIR, is_supabase_configured

app = FastAPI(title="BTechX API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "mode": "supabase" if is_supabase_configured() else "local-demo",
    }


app.mount("/", StaticFiles(directory=str(BASE_DIR), html=True), name="frontend")
