"""Phase 5: FastAPI entry point. Mounts API routers and the static UI."""
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import audit, auth as auth_api, chat, feedback, health, incidents, ingest
from app.auth import current_user
from app.config import get_settings
from app.db.session import init_db

logging.basicConfig(level=get_settings().log_level,
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")



@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="Enterprise Incident Response Copilot", version="0.2.0", lifespan=lifespan)


app.include_router(health.router)
app.include_router(auth_api.router, prefix="/api")
protected = [Depends(current_user)]   # 401 unless logged in (when AUTH_ENABLED)
app.include_router(incidents.router, prefix="/api", dependencies=protected)
app.include_router(chat.router, prefix="/api", dependencies=protected)
app.include_router(ingest.router, prefix="/api", dependencies=protected)
app.include_router(audit.router, prefix="/api", dependencies=protected)
app.include_router(feedback.router, prefix="/api", dependencies=protected)

app.mount("/static", StaticFiles(directory="app/static"), name="static")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse("app/static/index.html")
