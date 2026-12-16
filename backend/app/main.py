import asyncio
from contextlib import asynccontextmanager, suppress
import os
from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError


from app.api.loan_routes import router as loan_router
from app.api.chat_routes import router as chat_router

from app.api.document_routes import router as document_router
from app.api.mock_routes import router as mock_router
from app.dependencies import get_llm_service
from app.services.applications import database
from app.services.maintenance import maintain_database

@asynccontextmanager
async def lifespan(app):
    days = int(os.getenv("LENDBOT_RETENTION_DAYS", "30"))
    maintenance = asyncio.create_task(maintain_database(days))
    try:
        yield
    finally:
        maintenance.cancel()
        with suppress(asyncio.CancelledError):
            await maintenance


app = FastAPI(title="Loan Processing System", lifespan=lifespan)

allowed_origin = os.getenv("ALLOWED_ORIGIN")
allowed_origins = [allowed_origin] if allowed_origin else []
if allowed_origin == "https://loan-chatbot-nine.vercel.app":
    # The deployed consultation is also accessible through these Vercel aliases.
    allowed_origins.extend([
        "https://loan-chatbot-git-main-yuviiios-projects.vercel.app",
        "https://loan-chatbot-ow58uhaiw-yuviiios-projects.vercel.app",
    ])

from app.services.access import browser_access
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

app.state.allowed_origins = allowed_origins
app.middleware("http")(browser_access)


@app.exception_handler(SQLAlchemyError)
async def database_unavailable(request, exc):
    return JSONResponse({"detail": "The database is temporarily unavailable. Please retry."}, status_code=503,
                        headers={"Retry-After": "5"})


@app.exception_handler(RequestValidationError)
async def invalid_input(request, exc):
    return JSONResponse({"detail": "Check the format and range of the supplied fields."}, status_code=422)


app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(document_router, prefix="/api")
app.include_router(mock_router, prefix="/api")
app.include_router(loan_router, prefix="/api")
app.include_router(chat_router, prefix="/api")


@app.get("/health")
def health():
    try:
        with database().connect() as conn:
            conn.exec_driver_sql("SELECT 1")
    except SQLAlchemyError:
        return JSONResponse({"status": "unavailable", "database": "unavailable"}, status_code=503)
    return {"status": "ok", "database": "ok", "llm": get_llm_service().diagnostics()}
