from fastapi import APIRouter, HTTPException, Form, Query, Depends, UploadFile, File
from app.db import get_timesheet_collection, get_conn, get_mongo_client
from app.config import MONGO_DB_NAME
from app.utils import authorize
from datetime import datetime, date as date_cls, timedelta
import os
import json
from typing import Optional, Dict, Any, List
from fastapi.responses import StreamingResponse
from io import BytesIO
import openpyxl
from fastapi.responses import StreamingResponse
from io import BytesIO
import base64
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from PIL import Image
from docx2pdf import convert
import tempfile
import os


router = APIRouter(prefix="/api/timesheet", tags=["Timesheet"])


# ================================================================
# NEW COLLECTION → ASSIGNED TASKS (SAFE SEPARATE COLLECTION)
# ================================================================
def get_assigned_tasks_collection():
    client = get_mongo_client()
    db = client[MONGO_DB_NAME]
    return db["assigned_tasks"]


# ---------------- COMMON DATE HELPERS ----------------
def parse_ymd(date_str: str) -> date_cls:
    try:
        date_only = date_str.split("T")[0]
        return datetime.strptime(date_only, "%Y-%m-%d").date()
    except Exception:
        raise HTTPException(400, "Invalid date format. Use YYYY-MM-DD")


def day_start_end(d: date_cls):
    start = datetime.combine(d, datetime.min.time())
    end = datetime.combine(d, datetime.max.time())
    return start, end


@router.post("/assign_task")
def assign_task(
    email: str = Form(...),
    assignedTo: str = Form(...),
    project: str = Form(...),
    client: str = Form(...),
    task: str = Form(...),
    expectedHours: float = Form(None),
    dueDate: str = Form(None)
):
    # =========================================================
    # 1️⃣ Validate Manager / SBU
    # =========================================================
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT Name, RoleID FROM employees WHERE EmailID=%s",
        (email,)
    )
    mgr = cur.fetchone()
    cur.close(); conn.close()

    if not mgr or mgr["RoleID"] not in (1, 2):
        raise HTTPException(403, "Only Managers/SBU Heads can assign tasks")

    # =========================================================
    # 2️⃣ Prepare assigned tasks collection
    # =========================================================
    col = get_assigned_tasks_collection()

    # =========================================================
    # 🔒 3️⃣ SIGNATURE-BASED DUPLICATE PROTECTION
    # =========================================================
    signature = f"{assignedTo}|{project}|{client}|{task}".lower()

    # DB-level uniqueness is enforced by index
    existing = col.find_one({"signature": signature, "status": "pending"})
    if existing:
        return {
            "status": "ignored",
            "message": "Task already assigned to this employee"
        }

    # =========================================================
    # 4️⃣ Generate Task ID
    # =========================================================
    last = col.find_one(sort=[("taskID", -1)])
    task_id = "TSK-000001"
    if last and last.get("taskID"):
        task_id = f"TSK-{int(last['taskID'][4:]) + 1:06d}"

    # =========================================================
    # 5️⃣ Insert Assigned Task (NO DUPLICATES)
    # =========================================================
    col.insert_one({
        "taskID": task_id,
        "signature": signature,
        "assignedBy": email,
        "assignedByName": mgr["Name"],
        "assignedTo": assignedTo,
        "project": project,
        "client": client,
        "task": task,
        "expectedHours": expectedHours,
        "dueDate": dueDate,
        "status": "pending",
        "createdAt": datetime.utcnow()
    })

    return {
        "status": "success",
        "taskID": task_id,
        "message": "Task assigned successfully"
    }

# ================================================================
# 2️⃣ MY TASKS (Employee API)
# ================================================================
@router.get("/my_tasks")
def my_tasks(empID: str):
    col = get_assigned_tasks_collection()
    tasks = list(col.find({"assignedTo": empID}, {"_id": 0}))
    return {"status": "success", "tasks": tasks}

# ---------------- SUBMIT TIMESHEET ----------------

@router.post("/submit")
def submit_timesheet(
    empID: str = Form(...),
    date: str = Form(...),
    tasks: str = Form(...),
    totalHours: float = Form(...),
    attachments: List[UploadFile] = File(None)
):
    # =========================================================
    # 1️⃣ VALIDATE EMPLOYEE
    # =========================================================
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT empID, Name, Designation FROM employees WHERE empID=%s",
        (empID,)
    )
    emp = cur.fetchone()
    cur.close()
    conn.close()

    if not emp:
        raise HTTPException(404, "Employee not found")

    # =========================================================
    # 2️⃣ DATE VALIDATION
    # =========================================================
    selected_date_obj = parse_ymd(date)

    if selected_date_obj > date_cls.today():
        raise HTTPException(400, "Timesheet cannot be future dated")

    selected_dt = datetime.combine(selected_date_obj, datetime.min.time())

    # =========================================================
    # 3️⃣ PARSE TASKS JSON
    # =========================================================
    try:
        tasks_json = json.loads(tasks)
        if not isinstance(tasks_json, list):
            raise ValueError("tasks must be list")
    except:
        raise HTTPException(400, "Invalid tasks JSON format")

    # =========================================================
    # ⭐ 4️⃣ DEDUPLICATE TASKS (project + client + task)
    # =========================================================
    merged = {}
    for t in tasks_json:
        key = f"{t['project']}|{t['client']}|{t['task']}".lower()
        if key not in merged:
            merged[key] = {
                "project": t["project"],
                "client": t["client"],
                "task": t["task"],
                "hours": 0
            }
        merged[key]["hours"] += float(t.get("hours", 0))

    tasks_json = list(merged.values())

    # =========================================================
    # 5️⃣ FETCH ASSIGNED TASKS (PENDING) — for auto-completing assigned tasks
    # =========================================================
    assign_col = get_assigned_tasks_collection()
    assigned = list(assign_col.find(
        {
            "assignedTo": empID,
            "status": "pending"
        },
        {"_id": 0, "taskID": 1, "project": 1, "client": 1, "task": 1, "dueDate": 1}
    ))

    # =========================================================
    # ✅ 6️⃣ DUE DATE RESTRICTION REMOVED
    # Employees can always submit timesheets independently.
    # Manager task assignment is optional — not required to submit.
    # =========================================================

    # =========================================================
    # 7️⃣ DUPLICATE CHECK (SAME DATE)
    # =========================================================
    col = get_timesheet_collection()
    start, end = day_start_end(selected_date_obj)

    if col.find_one({
        "empID": empID,
        "SelectedDate": {"$gte": start, "$lte": end}
    }):
        raise HTTPException(400, "Timesheet already submitted for this date")

        # =========================================================
    # 8️⃣ FILE UPLOADS → SAVE INSIDE DB (NOT FILE SYSTEM)
    # =========================================================
    attachment_docs = []
    if attachments:
        for file in attachments:
            content = file.file.read()
            attachment_docs.append({
                "filename": file.filename,
                "content_type": file.content_type,
                "data": content
            })

    # =========================================================
    # 9️⃣ INSERT TIMESHEET (ONLY EMPLOYEE SUBMITTED TASKS)
    # =========================================================
    col.insert_one({
        "empID": emp["empID"],
        "Name": emp["Name"],
        "Designation": emp["Designation"],
        "SelectedDate": selected_dt,
        "DateSubmitted": date_cls.today().strftime("%Y-%m-%d"),
        "CreatedAt": datetime.utcnow(),
        "tasks": tasks_json,
        "totalHours": totalHours,
        "attachments": attachment_docs

    })

    # =========================================================
    # 🔥 10️⃣ MARK ASSIGNED TASKS AS COMPLETED (MATCH BY SIGNATURE)
    # =========================================================
    submitted_signatures = {
        f"{empID}|{t['project']}|{t['client']}|{t['task']}".lower()
        for t in tasks_json
    }

    assign_col.update_many(
        {
            "signature": {"$in": list(submitted_signatures)},
            "status": "pending"
        },
        {
            "$set": {
                "status": "completed",
                "completedAt": datetime.utcnow()
            }
        }
    )

    return {
        "status": "success",
        "message": "Timesheet submitted successfully ✔️"
    }

# ================================================================
# 📎 VIEW / DOWNLOAD ATTACHMENT FROM DB
# ================================================================

@router.get("/attachment")
def get_attachment(empID: str, date: str, index: int = 0):
    col = get_timesheet_collection()

    selected = parse_ymd(date)
    start, end = day_start_end(selected)

    record = col.find_one({
        "empID": empID,
        "SelectedDate": {"$gte": start, "$lte": end}
    })

    if not record or "attachments" not in record or not record["attachments"]:
        raise HTTPException(404, "No attachment found")

    attachments = record["attachments"]

    if index >= len(attachments):
        raise HTTPException(404, "Attachment index out of range")

    att = attachments[index]

    if not isinstance(att, dict) or "data" not in att:
        raise HTTPException(500, "Invalid attachment format")

    # ✅ MongoDB bson.Binary → plain bytes
    raw_data = att["data"]
    if not isinstance(raw_data, bytes):
        raw_data = bytes(raw_data)

    filename = att.get("filename", "file")
    ext = filename.split(".")[-1].lower()

    # ================================================================
    # ✅ CONVERT ALL FILE TYPES → PDF → open inline in browser
    # ================================================================
    try:
        # CASE 1: Already PDF
        if ext == "pdf":
            pdf_bytes = raw_data

        # CASE 2: Image → PDF
        elif ext in ["jpg", "jpeg", "png"]:
            tmp_img = tempfile.NamedTemporaryFile(delete=False, suffix="." + ext)
            tmp_img.write(raw_data)
            tmp_img.close()
            tmp_pdf = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
            tmp_pdf.close()
            image = Image.open(tmp_img.name)
            image.convert("RGB").save(tmp_pdf.name)
            with open(tmp_pdf.name, "rb") as f:
                pdf_bytes = f.read()
            os.remove(tmp_img.name)
            os.remove(tmp_pdf.name)

        # CASE 3: Text → PDF
        elif ext == "txt":
            tmp_pdf = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
            tmp_pdf.close()
            c = canvas.Canvas(tmp_pdf.name, pagesize=A4)
            text_obj = c.beginText(40, 800)
            text_obj.setFont("Helvetica", 11)
            lines = raw_data.decode("utf-8", errors="ignore").splitlines()
            for line in lines:
                text_obj.textLine(line)
                if text_obj.getY() < 50:
                    c.drawText(text_obj)
                    c.showPage()
                    text_obj = c.beginText(40, 800)
                    text_obj.setFont("Helvetica", 11)
            c.drawText(text_obj)
            c.showPage()
            c.save()
            with open(tmp_pdf.name, "rb") as f:
                pdf_bytes = f.read()
            os.remove(tmp_pdf.name)

        # CASE 4: Excel (xlsx/xls) → PDF via reportlab
        elif ext in ["xlsx", "xls"]:
            tmp_xlsx = tempfile.NamedTemporaryFile(delete=False, suffix="." + ext)
            tmp_xlsx.write(raw_data)
            tmp_xlsx.close()
            tmp_pdf = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
            tmp_pdf.close()

            wb = openpyxl.load_workbook(tmp_xlsx.name, data_only=True)
            ws = wb.active

            from reportlab.lib.pagesizes import A4, landscape
            from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
            from reportlab.lib.styles import getSampleStyleSheet
            from reportlab.lib import colors
            from reportlab.lib.units import mm

            doc = SimpleDocTemplate(
                tmp_pdf.name,
                pagesize=landscape(A4),
                leftMargin=10*mm, rightMargin=10*mm,
                topMargin=10*mm, bottomMargin=10*mm
            )

            styles = getSampleStyleSheet()
            elements = []

            # Title
            elements.append(Paragraph(f"<b>{filename}</b>", styles["Title"]))
            elements.append(Spacer(1, 6*mm))

            # Collect rows
            data = []
            for row in ws.iter_rows(values_only=True):
                row_data = [str(cell) if cell is not None else "" for cell in row]
                data.append(row_data)

            if data:
                col_count = len(data[0])
                page_w = landscape(A4)[0] - 20*mm
                col_w = page_w / col_count

                table = Table(data, colWidths=[col_w] * col_count, repeatRows=1)
                table.setStyle(TableStyle([
                    # Header row
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2C3E50")),
                    ("TEXTCOLOR",  (0, 0), (-1, 0), colors.white),
                    ("FONTNAME",   (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE",   (0, 0), (-1, 0), 9),
                    ("ALIGN",      (0, 0), (-1, 0), "CENTER"),
                    # Data rows
                    ("FONTNAME",   (0, 1), (-1, -1), "Helvetica"),
                    ("FONTSIZE",   (0, 1), (-1, -1), 8),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F2F2F2")]),
                    ("GRID",       (0, 0), (-1, -1), 0.5, colors.grey),
                    ("VALIGN",     (0, 0), (-1, -1), "MIDDLE"),
                    ("PADDING",    (0, 0), (-1, -1), 4),
                ]))
                elements.append(table)

            doc.build(elements)

            with open(tmp_pdf.name, "rb") as f:
                pdf_bytes = f.read()
            os.remove(tmp_xlsx.name)
            os.remove(tmp_pdf.name)

        # CASE 5: Word (docx) → PDF
        elif ext in ["docx", "doc"]:
            tmp_docx = tempfile.NamedTemporaryFile(delete=False, suffix="." + ext)
            tmp_docx.write(raw_data)
            tmp_docx.close()
            tmp_pdf = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
            tmp_pdf.close()
            convert(tmp_docx.name, tmp_pdf.name)
            with open(tmp_pdf.name, "rb") as f:
                pdf_bytes = f.read()
            os.remove(tmp_docx.name)
            os.remove(tmp_pdf.name)

        else:
            raise HTTPException(400, f"Unsupported file type: .{ext}")

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Failed to convert file to PDF: {str(e)}")

    # ✅ Return as inline PDF — opens directly in browser
    return StreamingResponse(
        BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{filename}.pdf"',
            "Content-Length": str(len(pdf_bytes)),
            "Cache-Control": "no-cache",
            "Access-Control-Allow-Origin": "*",
        }
    )


# ================================================================
# ⚠️ ALL REMAINING LOGIC (HISTORY / TEAM / UPDATE / DELETE) UNCHANGED
# I keep everything below EXACTLY as you provided.
# ================================================================
# ---------------- HISTORY FILTER ----------------
@router.get("/history")
def timesheet_history(
    empID: str = Query(...),
    project: Optional[str] = Query(None),
    date: Optional[str] = Query(None),
    fromDate: Optional[str] = Query(None),
    toDate: Optional[str] = Query(None),
    week: Optional[str] = Query(None),
    month: Optional[str] = Query(None)
):
    col = get_timesheet_collection()
    query: Dict[str, Any] = {"empID": empID}

    if project:
        query["tasks"] = {"$elemMatch": {"project": {"$regex": project, "$options": "i"}}}

    if date:
        d = parse_ymd(date)
        start, end = day_start_end(d)
        query["SelectedDate"] = {"$gte": start, "$lte": end}

    if (fromDate or toDate) and "SelectedDate" not in query:
        r = {}
        if fromDate:
            fd = parse_ymd(fromDate)
            r["$gte"] = datetime.combine(fd, datetime.min.time())
        if toDate:
            td = parse_ymd(toDate)
            r["$lte"] = datetime.combine(td, datetime.max.time())
        query["SelectedDate"] = r

    if week:
        today = date_cls.today()
        if week == "this":
            start = today - timedelta(days=today.weekday())
        elif week == "last":
            start = today - timedelta(days=today.weekday() + 7)
        else:
            y, w = week.split("-W")
            start = date_cls.fromisocalendar(int(y), int(w), 1)
        end = start + timedelta(days=6)
        query["SelectedDate"] = {
            "$gte": datetime.combine(start, datetime.min.time()),
            "$lte": datetime.combine(end, datetime.max.time())
        }

    if month:
        yyyy, mm = map(int, month.split("-"))
        start = date_cls(yyyy, mm, 1)
        next_m = date_cls(yyyy + 1, 1, 1) if mm == 12 else date_cls(yyyy, mm + 1, 1)
        end = next_m - timedelta(days=1)
        query["SelectedDate"] = {
            "$gte": datetime.combine(start, datetime.min.time()),
            "$lte": datetime.combine(end, datetime.max.time())
        }

    # 🔹 Fetch records
    results = list(col.find(query, {"_id": 0}).sort("SelectedDate", -1))

    # 🔥 IMPORTANT FIX:
    # Remove binary file data from attachments before returning JSON
    for rec in results:
        if "attachments" in rec:
            for att in rec["attachments"]:
                if "data" in att:
                    att.pop("data")   # ❌ remove bytes (prevents UnicodeDecodeError)

    return {"status": "success", "count": len(results), "records": results}


# ---------------- TEAM VIEW ----------------
@router.get("/team")
def team_timesheet_view(email: str = Query(...)):
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT ID, empID, Name, RoleID FROM employees WHERE EmailID=%s", (email,))
    user = cur.fetchone()
    cur.close(); conn.close()

    if not user:
        raise HTTPException(404, "User not found")

    role = user["RoleID"]
    user_id = user["ID"]
    col = get_timesheet_collection()

    if role == 3:
        return {"status": "forbidden", "message": "Only Managers and SBU Heads can view team timesheets."}

    if role == 1:
        conn = get_conn()
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT empID, ID FROM employees WHERE ReportingManagerID=%s AND RoleID=2", (user_id,))
        managers = cur.fetchall()
        cur.close(); conn.close()

        ids = [user["empID"]] + [m["empID"] for m in managers]
        manager_ids = [m["ID"] for m in managers]

        if manager_ids:
            placeholders = ",".join(["%s"] * len(manager_ids))
            conn = get_conn()
            cur = conn.cursor(dictionary=True)
            cur.execute(
                f"SELECT empID FROM employees WHERE ReportingManagerID IN ({placeholders})",
                tuple(manager_ids)
            )
            members = cur.fetchall()
            cur.close(); conn.close()

            ids += [m["empID"] for m in members]

        recs = list(col.find({"empID": {"$in": ids}}, {"_id": 0}).sort("SelectedDate", -1))
        return {"status": "success", "role": "SBU", "records": recs}

    if role == 2:
        conn = get_conn()
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT empID FROM employees WHERE ID=%s OR ReportingManagerID=%s", (user_id, user_id))
        rows = cur.fetchall()
        cur.close(); conn.close()

        ids = [r["empID"] for r in rows]
        recs = list(col.find({"empID": {"$in": ids}}, {"_id": 0}).sort("SelectedDate", -1))
        return {"status": "success", "role": "Manager", "records": recs}

    return {"status": "forbidden", "message": "Role not allowed to view team timesheets."}

# ---------------- UPDATE TIMESHEET ----------------

@router.patch("/update")
def update_timesheet(
    empID: str = Form(...),
    date: str = Form(...),
    tasks: str = Form(None),
    totalHours: float = Form(None)
):
    col = get_timesheet_collection()

    selected = parse_ymd(date)
    start, end = day_start_end(selected)

    old_doc = col.find_one({"empID": empID, "SelectedDate": {"$gte": start, "$lte": end}})
    if not old_doc:
        raise HTTPException(404, "No timesheet found for this date")

    # ⭐ 24-hour edit/delete protection
    created_date = old_doc["SelectedDate"].date()
    today = datetime.utcnow().date()

    if today > (created_date + timedelta(days=1)):
        raise HTTPException(
            403,
            "Timesheet can be edited only until the end of the next day after submission."
        )

    update_data = {}

    if tasks:
        try:
            update_data["tasks"] = json.loads(tasks)
        except:
            raise HTTPException(400, "Invalid tasks JSON")

    if totalHours is not None:
        update_data["totalHours"] = totalHours

    if not update_data:
        return {"status": "ignored", "message": "Nothing to update"}

    col.update_one({"_id": old_doc["_id"]}, {"$set": update_data})
    return {"status": "success", "message": "Timesheet updated successfully"}


# ---------------- DELETE TIMESHEET ----------------

@router.delete("/delete")
def delete_timesheet(empID: str = Query(...), date: str = Query(...)):
    col = get_timesheet_collection()

    d = parse_ymd(date)
    start, end = day_start_end(d)

    old_doc = col.find_one({"empID": empID, "SelectedDate": {"$gte": start, "$lte": end}})
    if not old_doc:
        raise HTTPException(404, "No timesheet found to delete")

    # ⭐ 24-hour delete protection
    created_date = old_doc["SelectedDate"].date()
    today = datetime.utcnow().date()

    if today > (created_date + timedelta(days=1)):
        raise HTTPException(
            403,
            "Timesheet can be deleted only until the end of the next day after submission."
        )

    result = col.delete_one({"_id": old_doc["_id"]})
    return {"status": "success", "message": "Timesheet deleted successfully"}

# ---------------- TEAM HIERARCHY (FINAL FIXED) ----------------
@router.get("/team_hierarchy")
def team_timesheet_hierarchy(
    email: str = Query(...),
    project: Optional[str] = Query(None),
    date: Optional[str] = Query(None),
    fromDate: Optional[str] = Query(None),
    toDate: Optional[str] = Query(None),
    week: Optional[str] = Query(None),
    month: Optional[str] = Query(None)
):
    # =========================================================
    # 1️⃣ FETCH LOGGED IN USER
    # =========================================================
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT ID, empID, RoleID, ReportingManagerID FROM employees WHERE EmailID=%s",
        (email,)
    )
    user = cur.fetchone()
    cur.close()
    conn.close()

    if not user:
        raise HTTPException(404, "User not found")

    user_id = user["ID"]
    role = user["RoleID"]
    user_empid = user["empID"]

    col = get_timesheet_collection()
    emp_ids = []

    # =========================================================
    # 2️⃣ ROLE BASED EMPLOYEE COLLECTION
    # =========================================================
    if role == 1:  # SBU
        conn = get_conn()
        cur = conn.cursor(dictionary=True)

        # Managers under SBU
        cur.execute(
            "SELECT ID, empID FROM employees WHERE ReportingManagerID=%s AND RoleID=2",
            (user_id,)
        )
        managers = cur.fetchall()

        manager_ids = [m["ID"] for m in managers]
        emp_ids = [user_empid] + [m["empID"] for m in managers]

        # Employees under those managers
        if manager_ids:
            placeholders = ",".join(["%s"] * len(manager_ids))
            cur.execute(
                f"SELECT empID FROM employees WHERE ReportingManagerID IN ({placeholders})",
                tuple(manager_ids)
            )
            members = cur.fetchall()
            emp_ids += [m["empID"] for m in members]

        cur.close()
        conn.close()

    elif role == 2:  # MANAGER
        conn = get_conn()
        cur = conn.cursor(dictionary=True)
        cur.execute(
            "SELECT empID FROM employees WHERE ID=%s OR ReportingManagerID=%s",
            (user_id, user_id)
        )
        fields = cur.fetchall()
        cur.close()
        conn.close()

        emp_ids = [f["empID"] for f in fields]

    else:  # EMPLOYEE
        emp_ids = [user_empid]

    # =========================================================
    # 3️⃣ BUILD QUERY
    # =========================================================
    query: Dict[str, Any] = {"empID": {"$in": emp_ids}}

    if project:
        query["tasks"] = {
            "$elemMatch": {"project": {"$regex": project, "$options": "i"}}
        }

    if date:
        d = parse_ymd(date)
        start, end = day_start_end(d)
        query["SelectedDate"] = {"$gte": start, "$lte": end}

    if (fromDate or toDate) and "SelectedDate" not in query:
        r = {}
        if fromDate:
            fd = parse_ymd(fromDate)
            r["$gte"] = datetime.combine(fd, datetime.min.time())
        if toDate:
            td = parse_ymd(toDate)
            r["$lte"] = datetime.combine(td, datetime.max.time())
        query["SelectedDate"] = r

    if week:
        year_str, week_str = week.split("-W")
        start = date_cls.fromisocalendar(int(year_str), int(week_str), 1)
        end = start + timedelta(days=6)
        query["SelectedDate"] = {
            "$gte": datetime.combine(start, datetime.min.time()),
            "$lte": datetime.combine(end, datetime.max.time())
        }

    if month:
        yyyy, mm = map(int, month.split("-"))
        start = date_cls(yyyy, mm, 1)
        next_m = date_cls(yyyy + 1, 1, 1) if mm == 12 else date_cls(yyyy, mm + 1, 1)
        end = next_m - timedelta(days=1)
        query["SelectedDate"] = {
            "$gte": datetime.combine(start, datetime.min.time()),
            "$lte": datetime.combine(end, datetime.max.time())
        }

    # =========================================================
    # 4️⃣ FETCH RECORDS
    # =========================================================
    results = list(col.find(query, {"_id": 0}).sort("SelectedDate", -1))

    # =========================================================
    # 🔥 5️⃣ CRITICAL FIX FOR ATTACHMENTS (TEAMVIEW)
    # - Ensure empID exists
    # - Convert SelectedDate to YYYY-MM-DD
    # - Remove binary file data (bytes)
    # =========================================================
    for rec in results:
        # Always send empID
        rec["empID"] = str(rec.get("empID", ""))

        # Convert datetime → string
        if isinstance(rec.get("SelectedDate"), datetime):
            rec["SelectedDate"] = rec["SelectedDate"].strftime("%Y-%m-%d")

        # Remove binary data from attachments
        if "attachments" in rec:
            for att in rec["attachments"]:
                if "data" in att:
                    att.pop("data")   # ❌ remove bytes, keep filename & type

    # =========================================================
    # 6️⃣ FINAL RESPONSE
    # =========================================================
    return {
        "status": "success",
        "count": len(results),
        "records": results
    }

# ---------------- MISSING TIMESHEETS ----------------

@router.get("/missing")
def missing_timesheets(
    email: str = Query(...),
    date: str = Query(..., description="YYYY-MM-DD")
):
    # =================================================
    # 1️⃣ FETCH LOGGED-IN USER
    # =================================================
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT ID, empID, RoleID FROM employees WHERE EmailID=%s",
        (email,)
    )
    user = cur.fetchone()
    cur.close()
    conn.close()
 
    if not user:
        raise HTTPException(404, "User not found")
 
    user_id = user["ID"]
    user_empid = user["empID"]
    role = user["RoleID"]
 
    if role == 3:
        return {
            "status": "forbidden",
            "message": "Only Managers / SBU Heads can view missing timesheets"
        }
 
    # =================================================
    # 2️⃣ COLLECT TEAM EMP IDS (HIERARCHY)
    # =================================================
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
 
    emp_ids = []
 
    # ---- SBU HEAD ----
    if role == 1:
        emp_ids.append(user_empid)
 
        # Managers
        cur.execute(
            "SELECT ID, empID FROM employees WHERE ReportingManagerID=%s AND RoleID=2",
            (user_id,)
        )
        managers = cur.fetchall()
        emp_ids.extend([m["empID"] for m in managers])
 
        manager_ids = [m["ID"] for m in managers]
        if manager_ids:
            placeholders = ",".join(["%s"] * len(manager_ids))
            cur.execute(
                f"""
                SELECT empID FROM employees
                WHERE ReportingManagerID IN ({placeholders})
                """,
                tuple(manager_ids)
            )
            members = cur.fetchall()
            emp_ids.extend([m["empID"] for m in members])
 
    # ---- MANAGER ----
    elif role == 2:
        cur.execute(
            "SELECT empID FROM employees WHERE ID=%s OR ReportingManagerID=%s",
            (user_id, user_id)
        )
        rows = cur.fetchall()
        emp_ids.extend([r["empID"] for r in rows])
 
    cur.close()
    conn.close()
 
    # =================================================
    # 3️⃣ NORMALIZE & REMOVE DUPLICATES
    # =================================================
    emp_ids = list(set(e.upper() for e in emp_ids))
 
    total_count = len(emp_ids)
 
    # =================================================
    # 4️⃣ DATE RANGE
    # =================================================
    selected_date = parse_ymd(date)
    start, end = day_start_end(selected_date)
 
    # =================================================
    # 5️⃣ FETCH SUBMITTED TIMESHEETS
    # =================================================
    col = get_timesheet_collection()
    submitted_docs = list(
        col.find({
            "empID": {"$in": emp_ids},
            "SelectedDate": {"$gte": start, "$lte": end}
        })
    )
 
    submitted_ids = {doc["empID"].upper() for doc in submitted_docs}
    submitted_count = len(submitted_ids)
 
    # =================================================
    # 6️⃣ FIND MISSING EMPLOYEES
    # =================================================
    missing_ids = [eid for eid in emp_ids if eid not in submitted_ids]
    missing_count = len(missing_ids)
 
    missing_users = []
    if missing_ids:
        conn = get_conn()
        cur = conn.cursor(dictionary=True)
        placeholders = ",".join(["%s"] * len(missing_ids))
        cur.execute(
            f"""
            SELECT empID, Name, EmailID
            FROM employees
            WHERE empID IN ({placeholders})
            ORDER BY Name
            """,
            tuple(missing_ids)
        )
        missing_users = cur.fetchall()
        cur.close()
        conn.close()
 
    # =================================================
    # 7️⃣ FINAL RESPONSE (COMPLETE & CORRECT)
    # =================================================
    return {
        "status": "success",
        "period": "daily",
        "date_value": date,
        "total_count": total_count,
        "submitted_count": submitted_count,
        "missing_count": missing_count,
        "missing_employees": missing_users
    }

# ================================================================
# 📥 DOWNLOAD MONTHLY TIMESHEET (EXCEL EXPORT)
# ================================================================
@router.get("/download_monthly")
def download_monthly_timesheet(
    email: str = Query(..., description="Logged-in user email"),
    empID: str = Query(..., description="Employee whose report is needed"),
    month: str = Query(..., description="Format: YYYY-MM")
):
    # ------------------------------------------------------------
    # 1️⃣ Get logged-in user role
    # ------------------------------------------------------------
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT ID, empID, Name, RoleID FROM employees WHERE EmailID=%s", (email,))
    user = cur.fetchone()
    cur.close(); conn.close()

    if not user:
        raise HTTPException(404, "Logged-in user not found")

    role = user["RoleID"]           # 1=SBU, 2=Manager, 3=Employee
    logged_empid = user["empID"]
    logged_user_id = user["ID"]

    # ------------------------------------------------------------
    # 2️⃣ Fetch TARGET employee (whose timesheet is requested)
    # ------------------------------------------------------------
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT ID, empID, ReportingManagerID, RoleID FROM employees WHERE empID=%s", (empID,))
    target = cur.fetchone()
    cur.close(); conn.close()

    if not target:
        raise HTTPException(404, "Target employee not found")

    target_id = target["ID"]
    target_manager = target["ReportingManagerID"]
    target_role = target["RoleID"]

    # ============================================================
    # 3️⃣ ACCESS CONTROL LOGIC (CRITICAL PART)
    # ============================================================

    # --------------------------
    # EMPLOYEE (RoleID 3)
    # --------------------------
    if role == 3:
        if empID != logged_empid:
            raise HTTPException(403, "Employees can download ONLY their own timesheets.")

    # --------------------------
    # MANAGER (RoleID 2)
    # --------------------------
    elif role == 2:
        # Allowed: self or direct reports
        if empID != logged_empid and target_manager != logged_user_id:
            raise HTTPException(
                403,
                "Managers can download only their own and their DIRECT TEAM's timesheets."
            )

    # --------------------------
    # SBU HEAD (RoleID 1)
    # --------------------------
    elif role == 1:
        # Step 1: Get all managers under this SBU
        conn = get_conn()
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT ID FROM employees WHERE ReportingManagerID=%s AND RoleID=2", (logged_user_id,))
        manager_ids = [m["ID"] for m in cur.fetchall()]
        cur.close(); conn.close()

        # (A) SBU downloading their own file → allowed
        if empID == logged_empid:
            pass  # allowed

        # (B) SBU downloading a manager under them → allowed
        elif target_id in manager_ids:
            pass

        else:
            # Step 2: Get all employees under those managers
            if manager_ids:
                placeholders = ",".join(["%s"] * len(manager_ids))
                conn = get_conn()
                cur = conn.cursor(dictionary=True)
                cur.execute(
                    f"SELECT ID FROM employees WHERE ReportingManagerID IN ({placeholders})",
                    tuple(manager_ids)
                )
                team_ids = [e["ID"] for e in cur.fetchall()]
                cur.close(); conn.close()
            else:
                team_ids = []

            # (C) SBU downloading employees under managers → allowed
            if target_id not in team_ids:
                raise HTTPException(
                    403,
                    "SBU can download only: their own, managers under them, and employees under those managers."
                )

    # ============================================================
    # 4️⃣ CALCULATE MONTH RANGE
    # ============================================================
    try:
        yyyy, mm = map(int, month.split("-"))
        month_start = date_cls(yyyy, mm, 1)
        next_month = date_cls(yyyy + (mm // 12), (mm % 12) + 1, 1)
        month_end = next_month - timedelta(days=1)
    except:
        raise HTTPException(400, "Invalid month format. Use YYYY-MM")

    start_dt = datetime.combine(month_start, datetime.min.time())
    end_dt = datetime.combine(month_end, datetime.max.time())

    # ============================================================
    # 5️⃣ FETCH MONTHLY TIMESHEET RECORDS
    # ============================================================
    col = get_timesheet_collection()

    rows = list(col.find(
        {
            "empID": empID,
            "SelectedDate": {"$gte": start_dt, "$lte": end_dt}
        },
        {"_id": 0}
    ).sort("SelectedDate", 1))

    if not rows:
        raise HTTPException(404, "No timesheets found for this employee in the selected month.")

    # ============================================================
    # 6️⃣ CREATE EXCEL WORKBOOK
    # ============================================================
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"{month}"

    ws.append(["Date", "Project", "Client", "Task", "Hours"])

    total_hours = 0

    for entry in rows:
        date_str = entry["SelectedDate"].strftime("%Y-%m-%d")
        for t in entry["tasks"]:
            ws.append([
                date_str,
                t.get("project", ""),
                t.get("client", ""),
                t.get("task", ""),
                t.get("hours", 0)
            ])
            total_hours += float(t.get("hours", 0))

    ws.append(["", "", "", "TOTAL HOURS", total_hours])

    # ============================================================
    # 7️⃣ RETURN EXCEL FILE AS DOWNLOAD
    # ============================================================
    stream = BytesIO()
    wb.save(stream)
    stream.seek(0)

    filename = f"Timesheet_{empID}_{month}.xlsx"

    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )