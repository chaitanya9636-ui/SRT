"""
chat_websocket.py  –  WebSocket connection manager
====================================================
Handles:
  • Persistent WebSocket connections per user (email → wss)
  • Typing indicator broadcast  (reads conversation from MongoDB)

Message *sending* is handled by the REST API in chat.py — NOT here.
"""

from fastapi import WebSocket, WebSocketDisconnect
from pymongo import MongoClient
import json

from app.config import MONGO_URL, MONGO_DB_NAME


# ---------------------------------------------------------------
# Connection Manager
# ---------------------------------------------------------------
class ConnectionManager:
    def __init__(self):
        self.active: dict[str, WebSocket] = {}   # email → websocket


manager = ConnectionManager()


# ---------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------
def _get_conversation(chat_guid: str) -> dict | None:
    client = MongoClient(MONGO_URL)
    db     = client[MONGO_DB_NAME]
    return db["conversations"].find_one({"chat_guid": chat_guid})


# ---------------------------------------------------------------
# Main WebSocket endpoint handler
# ---------------------------------------------------------------
async def websocket_endpoint(websocket: WebSocket, email: str):
    """
    Registers the user's WebSocket connection.
    Listens for:
      { "type": "typing", "chat_guid": "<guid>" }
    """
    await websocket.accept()
    manager.active[email] = websocket

    try:
        while True:
            raw     = await websocket.receive_text()
            payload = json.loads(raw)

            if payload.get("type") == "typing":
                await _handle_typing(payload, sender_email=email)

    except WebSocketDisconnect:
        manager.active.pop(email, None)


# ---------------------------------------------------------------
# Typing indicator
# ---------------------------------------------------------------
async def _handle_typing(payload: dict, sender_email: str):
    """
    Broadcasts a typing indicator to the other participant(s)
    in the given conversation.
    """
    chat_guid = payload.get("chat_guid")
    if not chat_guid:
        return

    conv = _get_conversation(chat_guid)
    if not conv:
        return

    for participant in conv.get("participants", []):
        recipient_email = participant["email"]
        if recipient_email == sender_email:
            continue

        ws = manager.active.get(recipient_email)
        if ws:
            try:
                await ws.send_json({
                    "type":      "typing",
                    "chat_guid": chat_guid,
                    "sender":    sender_email,
                })
            except Exception:
                pass