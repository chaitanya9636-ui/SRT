"""
chat.py  –  Chat module (MongoDB backend)
==========================================
Collection: "conversations"  inside MONGO_DB_NAME database

Document structure — DIRECT chat:
{
  "chat_guid":    str (UUID, unique),
  "chat_type":    "direct",
  "participants": [{"user_id": int, "email": str, "name": str}, ...],
  "messages":     [...],
  "created_at":   datetime,
  "updated_at":   datetime
}

Document structure — GROUP chat:
{
  "chat_guid":    str (UUID, unique),
  "chat_type":    "group",
  "group_name":   str,
  "group_avatar": str  (emoji or initials — optional),
  "created_by":   {"user_id": int, "email": str, "name": str},
  "admins":       [user_id, ...],   # user_ids who can add/remove members
  "participants": [{"user_id": int, "email": str, "name": str}, ...],
  "messages":     [...],
  "created_at":   datetime,
  "updated_at":   datetime
}

Messages (embedded — same for both types):
{
  "message_guid": str,
  "sender_id":    int,
  "sender_email": str,
  "sender_name":  str,
  "message_text": str,
  "created_at":   datetime,
  "delivered_at": datetime,
  "seen_at":      datetime | None
}
"""

from fastapi import APIRouter, HTTPException, Query, Body
from pymongo import MongoClient, DESCENDING
from pymongo.errors import DuplicateKeyError
from datetime import datetime, timezone
from typing import List
import uuid

from app.config import MONGO_URL, MONGO_DB_NAME
from app.chat_websocket import manager


# ---------------------------------------------------------------
# DB helper
# ---------------------------------------------------------------
def _get_conversations_col():
    client = MongoClient(MONGO_URL)
    return client[MONGO_DB_NAME]["conversations"]


def ensure_chat_indexes():
    """Call once at startup. Idempotent."""
    col = _get_conversations_col()
    col.create_index("chat_guid", unique=True)
    col.create_index("participants.user_id")
    col.create_index([("updated_at", DESCENDING)])


# ---------------------------------------------------------------
# Router
# ---------------------------------------------------------------
router = APIRouter(prefix="/api/chat", tags=["Chat"])


# ---------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------
def _get_employee(email: str) -> dict:
    from app.db import get_conn
    conn = get_conn()
    cur  = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT ID, Name, EmailID, RoleID FROM employees WHERE EmailID=%s",
        (email,)
    )
    emp = cur.fetchone()
    cur.close()
    conn.close()
    if not emp:
        raise HTTPException(404, f"Employee not found: {email}")
    return emp


def _get_employee_by_id(user_id: int) -> dict:
    from app.db import get_conn
    conn = get_conn()
    cur  = conn.cursor(dictionary=True)
    cur.execute("SELECT ID, Name, EmailID FROM employees WHERE ID=%s", (user_id,))
    emp = cur.fetchone()
    cur.close()
    conn.close()
    if not emp:
        raise HTTPException(404, f"Employee ID not found: {user_id}")
    return emp


# ---------------------------------------------------------------
# SEARCH EMPLOYEES  (unchanged — reads MySQL)
# ---------------------------------------------------------------
@router.get("/search")
def search_employees(viewer_email: str = Query(...), q: str = Query(...)):
    from app.db import get_conn
    conn = get_conn()
    cur  = conn.cursor(dictionary=True)
    like = f"%{q}%"
    cur.execute(
        """
        SELECT ID, Name, EmailID
        FROM employees
        WHERE EmailID != %s
          AND (Name LIKE %s OR EmailID LIKE %s)
        ORDER BY Name ASC
        LIMIT 10
        """,
        (viewer_email, like, like)
    )
    results = cur.fetchall()
    cur.close()
    conn.close()
    return results


# ================================================================
# DIRECT CHAT  (all existing — completely unchanged)
# ================================================================

@router.post("/direct")
def create_or_get_direct_chat(
    sender_email:   str = Query(...),
    receiver_email: str = Query(...)
):
    sender   = _get_employee(sender_email)
    receiver = _get_employee(receiver_email)
    col      = _get_conversations_col()

    existing = col.find_one({
        "chat_type":            "direct",
        "participants.user_id": {"$all": [sender["ID"], receiver["ID"]]}
    })
    if existing:
        return {"chat_guid": existing["chat_guid"]}

    now       = datetime.now(timezone.utc)
    chat_guid = str(uuid.uuid4())

    doc = {
        "chat_guid":    chat_guid,
        "chat_type":    "direct",
        "participants": [
            {"user_id": sender["ID"],   "email": sender_email,   "name": sender["Name"]},
            {"user_id": receiver["ID"], "email": receiver_email, "name": receiver["Name"]},
        ],
        "messages":   [],
        "created_at": now,
        "updated_at": now,
    }
    try:
        col.insert_one(doc)
    except DuplicateKeyError:
        existing = col.find_one({"chat_guid": chat_guid})
        return {"chat_guid": existing["chat_guid"]}

    return {"chat_guid": chat_guid}


# ----------------------------------------------------------------
# LIST CHATS  (direct + group together)
# ----------------------------------------------------------------
@router.get("/list")
def list_my_chats(viewer_email: str = Query(...)):
    viewer    = _get_employee(viewer_email)
    viewer_id = viewer["ID"]
    col       = _get_conversations_col()

    cursor = col.find(
        {"participants.user_id": viewer_id},
        projection={
            "chat_guid":    1,
            "chat_type":    1,
            "group_name":   1,
            "group_avatar": 1,
            "participants": 1,
            "created_at":   1,
            "updated_at":   1,
            "messages":     {"$slice": -1}
        },
        sort=[("updated_at", DESCENDING)]
    )

    result = []
    for conv in cursor:
        last_msg = conv["messages"][-1] if conv.get("messages") else None

        if conv["chat_type"] == "group":
            result.append({
                "chat_guid":         conv["chat_guid"],
                "chat_type":         "group",
                "group_name":        conv.get("group_name", "Group"),
                "group_avatar":      conv.get("group_avatar", "👥"),
                "participant_count": len(conv.get("participants", [])),
                "participants":      conv.get("participants", []),
                "created_at":        conv["created_at"].isoformat(),
                "last_message_at":   last_msg["created_at"].isoformat() if last_msg else None,
                "last_message_text": last_msg["message_text"]            if last_msg else None,
                "last_message_by":   last_msg.get("sender_name")         if last_msg else None,
            })
        else:
            other = next(
                (p for p in conv["participants"] if p["user_id"] != viewer_id),
                None
            )
            if not other:
                continue
            result.append({
                "chat_guid":         conv["chat_guid"],
                "chat_type":         "direct",
                "participant_name":  other["name"],
                "participant_email": other["email"],
                "created_at":        conv["created_at"].isoformat(),
                "last_message_at":   last_msg["created_at"].isoformat() if last_msg else None,
                "last_message_text": last_msg["message_text"]            if last_msg else None,
            })

    return result


# ----------------------------------------------------------------
# GET MESSAGES  (unchanged logic — works for both types)
# ----------------------------------------------------------------
@router.get("/{chat_guid}/messages")
def get_messages(
    chat_guid:    str,
    viewer_email: str = Query(...),
    limit:        int = Query(default=30, ge=1, le=200)
):
    viewer    = _get_employee(viewer_email)
    viewer_id = viewer["ID"]
    col       = _get_conversations_col()

    conv = col.find_one(
        {"chat_guid": chat_guid, "participants.user_id": viewer_id},
        projection={"messages": {"$slice": -limit}}
    )
    if not conv:
        raise HTTPException(403, "Not allowed or chat not found")

    return [
        {
            "message_guid": m.get("message_guid"),
            "message_text": m["message_text"],
            "sender_id":    m["sender_id"],
            "sender_email": m["sender_email"],
            "sender_name":  m.get("sender_name", m["sender_email"]),
            "created_at":   m["created_at"].isoformat(),
            "delivered_at": m["delivered_at"].isoformat() if m.get("delivered_at") else None,
            "seen_at":      m["seen_at"].isoformat()       if m.get("seen_at")       else None,
        }
        for m in conv.get("messages", [])
    ]


# ----------------------------------------------------------------
# SEND MESSAGE  (unchanged — works for both types via same logic)
# ----------------------------------------------------------------
@router.post("/{chat_guid}/send")
async def send_message(
    chat_guid:    str,
    sender_email: str = Query(...),
    message:      str = Body(...)
):
    sender    = _get_employee(sender_email)
    sender_id = sender["ID"]
    col       = _get_conversations_col()

    conv = col.find_one({
        "chat_guid":            chat_guid,
        "participants.user_id": sender_id
    })
    if not conv:
        raise HTTPException(403, "Not a participant in this chat")

    now          = datetime.now(timezone.utc)
    message_guid = str(uuid.uuid4())

    new_message = {
        "message_guid": message_guid,
        "sender_id":    sender_id,
        "sender_email": sender_email,
        "sender_name":  sender["Name"],
        "message_text": message,
        "created_at":   now,
        "delivered_at": now,
        "seen_at":      None,
    }

    col.update_one(
        {"chat_guid": chat_guid},
        {
            "$push": {"messages": new_message},
            "$set":  {"updated_at": now}
        }
    )

    # Realtime push to all participants
    for p in conv["participants"]:
        ws = manager.active.get(p["email"])
        if ws:
            try:
                await ws.send_json({
                    "type":         "new_message",
                    "chat_guid":    chat_guid,
                    "chat_type":    conv.get("chat_type", "direct"),
                    "message":      message,
                    "sender_email": sender_email,
                    "sender_name":  sender["Name"],
                    "message_guid": message_guid,
                    "created_at":   now.isoformat(),
                })
            except Exception:
                pass

    return {"status": "sent", "message_guid": message_guid}


# ----------------------------------------------------------------
# MARK SEEN  (unchanged)
# ----------------------------------------------------------------
@router.patch("/{chat_guid}/seen")
async def mark_seen(chat_guid: str, viewer_email: str = Query(...)):
    viewer    = _get_employee(viewer_email)
    viewer_id = viewer["ID"]
    col       = _get_conversations_col()
    now       = datetime.now(timezone.utc)

    col.update_one(
        {"chat_guid": chat_guid},
        {"$set": {"messages.$[elem].seen_at": now}},
        array_filters=[{"elem.sender_id": {"$ne": viewer_id}, "elem.seen_at": None}]
    )

    for email, ws in manager.active.items():
        if email != viewer_email:
            try:
                await ws.send_json({"type": "seen", "chat_guid": chat_guid})
            except Exception:
                pass

    return {"status": "seen"}


# ----------------------------------------------------------------
# UNREAD COUNTS  (unchanged)
# ----------------------------------------------------------------
@router.get("/unread-counts")
def get_unread_counts(viewer_email: str = Query(...)):
    viewer    = _get_employee(viewer_email)
    viewer_id = viewer["ID"]
    col       = _get_conversations_col()

    pipeline = [
        {"$match": {"participants.user_id": viewer_id}},
        {"$project": {
            "chat_guid": 1,
            "unread": {
                "$size": {
                    "$filter": {
                        "input": "$messages",
                        "as":    "m",
                        "cond": {
                            "$and": [
                                {"$ne": ["$$m.sender_id", viewer_id]},
                                {"$eq": ["$$m.seen_at",   None]}
                            ]
                        }
                    }
                }
            }
        }}
    ]

    result = {}
    for row in col.aggregate(pipeline):
        result[row["chat_guid"]] = row["unread"]
    return result


# ----------------------------------------------------------------
# DELETE CHAT  (unchanged — completely deletes from DB)
# ----------------------------------------------------------------
@router.delete("/{chat_guid}")
def delete_chat(chat_guid: str, viewer_email: str = Query(...)):
    viewer    = _get_employee(viewer_email)
    viewer_id = viewer["ID"]
    col       = _get_conversations_col()

    conv = col.find_one({
        "chat_guid":            chat_guid,
        "participants.user_id": viewer_id
    })
    if not conv:
        raise HTTPException(404, "Chat not found or access denied")

    col.delete_one({"chat_guid": chat_guid})
    return {"status": "ok", "message": "Chat deleted successfully"}


# ================================================================
# GROUP CHAT  (NEW — does NOT touch any existing functionality)
# ================================================================

# ----------------------------------------------------------------
# CREATE GROUP
# ----------------------------------------------------------------
@router.post("/group/create")
def create_group(
    creator_email:    str        = Query(...),
    group_name:       str        = Query(...),
    member_emails:    List[str]  = Body(...),   # list of emails to add
    group_avatar:     str        = Query(default="👥")
):
    """
    Create a new group chat.
    creator_email  = who creates the group (auto-added as admin + member)
    member_emails  = list of other member emails
    group_name     = display name for the group
    """
    creator = _get_employee(creator_email)

    # Build participants list (creator + members, deduplicated)
    seen_ids   = set()
    participants = []

    def _add(emp):
        if emp["ID"] not in seen_ids:
            seen_ids.add(emp["ID"])
            participants.append({
                "user_id": emp["ID"],
                "email":   emp["EmailID"],
                "name":    emp["Name"],
            })

    _add(creator)
    for email in member_emails:
        if email.strip() and email.strip() != creator_email:
            try:
                _add(_get_employee(email.strip()))
            except HTTPException:
                pass   # skip invalid emails silently

    if len(participants) < 2:
        raise HTTPException(400, "Group must have at least 2 members")

    now       = datetime.now(timezone.utc)
    chat_guid = str(uuid.uuid4())

    doc = {
        "chat_guid":    chat_guid,
        "chat_type":    "group",
        "group_name":   group_name.strip(),
        "group_avatar": group_avatar,
        "created_by":   {"user_id": creator["ID"], "email": creator_email, "name": creator["Name"]},
        "admins":       [creator["ID"]],
        "participants": participants,
        "messages":     [],
        "created_at":   now,
        "updated_at":   now,
    }

    try:
        _get_conversations_col().insert_one(doc)
    except DuplicateKeyError:
        raise HTTPException(500, "Group creation conflict, please retry")

    return {
        "chat_guid":  chat_guid,
        "group_name": group_name,
        "members":    len(participants)
    }


# ----------------------------------------------------------------
# GET GROUP INFO
# ----------------------------------------------------------------
@router.get("/group/{chat_guid}/info")
def get_group_info(chat_guid: str, viewer_email: str = Query(...)):
    """Returns group metadata + participant list."""
    viewer    = _get_employee(viewer_email)
    viewer_id = viewer["ID"]
    col       = _get_conversations_col()

    conv = col.find_one(
        {"chat_guid": chat_guid, "chat_type": "group", "participants.user_id": viewer_id},
        projection={"messages": 0}
    )
    if not conv:
        raise HTTPException(404, "Group not found or access denied")

    return {
        "chat_guid":    conv["chat_guid"],
        "group_name":   conv.get("group_name"),
        "group_avatar": conv.get("group_avatar", "👥"),
        "created_by":   conv.get("created_by"),
        "admins":       conv.get("admins", []),
        "participants": conv.get("participants", []),
        "created_at":   conv["created_at"].isoformat(),
    }


# ----------------------------------------------------------------
# ADD MEMBER TO GROUP
# ----------------------------------------------------------------
@router.post("/group/{chat_guid}/add-member")
def add_member_to_group(
    chat_guid:      str,
    requester_email: str = Query(...),
    new_member_email: str = Query(...)
):
    """Only group admins can add members."""
    requester  = _get_employee(requester_email)
    new_member = _get_employee(new_member_email)
    col        = _get_conversations_col()

    conv = col.find_one({"chat_guid": chat_guid, "chat_type": "group"})
    if not conv:
        raise HTTPException(404, "Group not found")

    if requester["ID"] not in conv.get("admins", []):
        raise HTTPException(403, "Only admins can add members")

    # Already a member?
    existing_ids = [p["user_id"] for p in conv.get("participants", [])]
    if new_member["ID"] in existing_ids:
        raise HTTPException(400, "User is already a member")

    col.update_one(
        {"chat_guid": chat_guid},
        {"$push": {"participants": {
            "user_id": new_member["ID"],
            "email":   new_member_email,
            "name":    new_member["Name"],
        }}}
    )
    return {"status": "ok", "message": f"{new_member['Name']} added to group"}


# ----------------------------------------------------------------
# REMOVE MEMBER FROM GROUP
# ----------------------------------------------------------------
@router.delete("/group/{chat_guid}/remove-member")
def remove_member_from_group(
    chat_guid:        str,
    requester_email:  str = Query(...),
    member_email:     str = Query(...)
):
    """
    Admin can remove anyone.
    A non-admin can only remove themselves (leave group).
    """
    requester = _get_employee(requester_email)
    member    = _get_employee(member_email)
    col       = _get_conversations_col()

    conv = col.find_one({"chat_guid": chat_guid, "chat_type": "group"})
    if not conv:
        raise HTTPException(404, "Group not found")

    is_admin         = requester["ID"] in conv.get("admins", [])
    is_self_removing = requester["ID"] == member["ID"]

    if not is_admin and not is_self_removing:
        raise HTTPException(403, "Only admins can remove other members")

    col.update_one(
        {"chat_guid": chat_guid},
        {"$pull": {"participants": {"user_id": member["ID"]}}}
    )

    # Remove from admins list too if they were admin
    col.update_one(
        {"chat_guid": chat_guid},
        {"$pull": {"admins": member["ID"]}}
    )

    # If no participants left — delete group
    updated = col.find_one({"chat_guid": chat_guid})
    if updated and len(updated.get("participants", [])) == 0:
        col.delete_one({"chat_guid": chat_guid})
        return {"status": "ok", "message": "Group deleted (no members left)"}

    return {"status": "ok", "message": f"{member['Name']} removed from group"}


# ----------------------------------------------------------------
# MAKE ADMIN
# ----------------------------------------------------------------
@router.patch("/group/{chat_guid}/make-admin")
def make_admin(
    chat_guid:       str,
    requester_email: str = Query(...),
    member_email:    str = Query(...)
):
    """Existing admin can promote another member to admin."""
    requester = _get_employee(requester_email)
    member    = _get_employee(member_email)
    col       = _get_conversations_col()

    conv = col.find_one({"chat_guid": chat_guid, "chat_type": "group"})
    if not conv:
        raise HTTPException(404, "Group not found")

    if requester["ID"] not in conv.get("admins", []):
        raise HTTPException(403, "Only admins can promote members")

    member_ids = [p["user_id"] for p in conv.get("participants", [])]
    if member["ID"] not in member_ids:
        raise HTTPException(400, "User is not a group member")

    if member["ID"] in conv.get("admins", []):
        raise HTTPException(400, "User is already an admin")

    col.update_one(
        {"chat_guid": chat_guid},
        {"$push": {"admins": member["ID"]}}
    )
    return {"status": "ok", "message": f"{member['Name']} is now an admin"}


# ----------------------------------------------------------------
# UPDATE GROUP NAME / AVATAR
# ----------------------------------------------------------------
@router.patch("/group/{chat_guid}/update")
def update_group(
    chat_guid:       str,
    requester_email: str = Query(...),
    group_name:      str = Query(default=None),
    group_avatar:    str = Query(default=None)
):
    """Only admins can rename the group or change avatar."""
    requester = _get_employee(requester_email)
    col       = _get_conversations_col()

    conv = col.find_one({"chat_guid": chat_guid, "chat_type": "group"})
    if not conv:
        raise HTTPException(404, "Group not found")

    if requester["ID"] not in conv.get("admins", []):
        raise HTTPException(403, "Only admins can update group info")

    update_fields = {}
    if group_name:
        update_fields["group_name"]   = group_name.strip()
    if group_avatar:
        update_fields["group_avatar"] = group_avatar.strip()

    if not update_fields:
        raise HTTPException(400, "Nothing to update")

    col.update_one({"chat_guid": chat_guid}, {"$set": update_fields})
    return {"status": "ok", "updated": update_fields}


# ----------------------------------------------------------------
# DELETE GROUP  (admin only)
# ----------------------------------------------------------------
@router.delete("/group/{chat_guid}")
def delete_group(chat_guid: str, requester_email: str = Query(...)):
    """Only admins can delete the entire group."""
    requester = _get_employee(requester_email)
    col       = _get_conversations_col()

    conv = col.find_one({"chat_guid": chat_guid, "chat_type": "group"})
    if not conv:
        raise HTTPException(404, "Group not found")

    if requester["ID"] not in conv.get("admins", []):
        raise HTTPException(403, "Only admins can delete the group")

    col.delete_one({"chat_guid": chat_guid})
    return {"status": "ok", "message": "Group deleted"}