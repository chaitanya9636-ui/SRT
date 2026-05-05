from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv

from app.auth import router as auth_router
from app.dashboard import router as dashboard_router
from app.reflections import router as reflection_router
from app.timesheet import router as timesheet_router
from app.ai import router as ai_router
from app.ml_routes import router as ml_router
from ml.reports_api import router as reports_router
# 🔥 ADD THIS
from ml.scheduler import start_scheduler
from app.chat import router as chat_router, ensure_chat_indexes
from app.chat_websocket import websocket_endpoint
from fastapi import WebSocket
from app.rag_reflection import router as rag_router

load_dotenv()

app = FastAPI(title="MyReflection Login API")


# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Routers
app.include_router(auth_router)
app.include_router(dashboard_router)
app.include_router(reflection_router)
app.include_router(timesheet_router)
app.include_router(rag_router)
app.include_router(ai_router)
app.include_router(ml_router)
app.include_router(reports_router)
app.include_router(chat_router)

# 🔥 START SCHEDULER ON APP STARTUP
@app.on_event("startup")
def startup_event():
    start_scheduler(app)
    ensure_chat_indexes()   # Create MongoDB chat indexes on startup

@app.websocket("/ws/chat")
async def chat_ws(ws: WebSocket, email: str):
    await websocket_endpoint(ws, email)