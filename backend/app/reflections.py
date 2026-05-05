# =============================
# reflections.py
# Core Reflection Endpoints (Submission, View, Hierarchy, Reports)
# =============================

import os
import calendar
import threading
from app.rag_reflection import index_reflection
from datetime import datetime, timedelta, date
from fastapi import APIRouter, HTTPException, Form, Query
from bson import ObjectId

# App Imports
from app.db import get_conn, get_reflection_collection
from app.utils import authorize
from app.ml_routes import generate_skill_analysis

# ML Imports
from ml.skills_ml import predict_skills_for_text
from ml.sentiment import analyze_sentiment

# -----------------------------
# CONSTANTS & QUESTIONS
# -----------------------------
QUESTIONS = {
    "daily": [
        "What went well today and what did you learn?",
        "What didn't go well today and what did you learn?",
        "What are you planning to do or achieve tomorrow?"
    ],
    "weekly": [
        "What went well this week and what did you learn?",
        "What didn't go well this week and what did you learn?",
        "What are you planning to do or achieve next week?"
    ],
    "monthly": [
        "What went well this month and what did you learn?",
        "What didn't go well this month and what did you learn?",
        "What are you planning to do or achieve next month?"
    ]
}

router = APIRouter(prefix="/api/reflection", tags=["Reflections"])

# -----------------------------
# GET QUESTIONS
# -----------------------------
@router.get("/questions")
def get_questions(period: str = Query("daily")):
    if period not in QUESTIONS:
        raise HTTPException(400, "Invalid reflection period")
    return {"status": "success", "period": period, "questions": QUESTIONS[period]}

# -----------------------------
# SUBMIT REFLECTION
# -----------------------------
@router.post("/submit")
def submit_reflection(
    email: str = Form(...),
    period: str = Form(...),
    selected_date: str = Form(...),
    q1: str = Form(...),
    q2: str = Form(...),
    q3: str = Form(...)
):
    period = period.lower().strip()
    if period not in QUESTIONS:
        raise HTTPException(400, f"Invalid period '{period}'")

    week_start = week_end = None
    month_name = None
    year_val = None

    try:
        if period == "daily":
            selected_dt_date = datetime.fromisoformat(selected_date).date()

        elif period == "weekly":
            y, w = selected_date.split("-W")
            year_val, week_int = int(y), int(w)
            selected_dt_date = date.fromisocalendar(year_val, week_int, 1)
            week_start = datetime.combine(selected_dt_date, datetime.min.time())
            week_end = datetime.combine(selected_dt_date + timedelta(days=6), datetime.min.time())

        elif period == "monthly":
            year_val, month_val = map(int, selected_date.split("-"))
            selected_dt_date = date(year_val, month_val, 1)
            month_name = calendar.month_name[month_val]

    except:
        raise HTTPException(400, "Invalid selected_date format")

    if selected_dt_date > datetime.now().date():
        raise HTTPException(400, "Cannot submit reflection for future dates.")

    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT ID, empID, Name, RoleID, ReportingManagerID FROM employees WHERE EmailID=%s",
        (email,)
    )
    user = cur.fetchone()
    cur.close()
    conn.close()

    if not user:
        raise HTTPException(404, "Employee not found")

    col = get_reflection_collection()

    selected_dt_datetime = week_start if period == "weekly" else datetime.combine(
        selected_dt_date, datetime.min.time()
    )

    if col.find_one({
        "Email": email,
        "PeriodType": period,
        "SelectedDate": selected_dt_datetime
    }):
        return {
            "status": "failed",
            "message": f"You already submitted a {period} reflection for this date."
        }

    q1_answers = q1.split(" | ")
    q2_answers = q2.split(" | ")
    q3_answers = q3.split(" | ")

    q1_text = " ".join(q1_answers)
    q2_text = " ".join(q2_answers)
    q3_text = " ".join(q3_answers)

    q1_skills = predict_skills_for_text(q1_text)
    q1_skill_scores = {s: 1.0 for s in q1_skills}

    q1_sentiment = analyze_sentiment(q1_text)
    q2_sentiment = analyze_sentiment(q2_text)
    q3_sentiment = analyze_sentiment(q3_text)

    def generate_reflection_id():
        last = col.find_one(
            {"ReflectionID": {"$exists": True}},
            sort=[("ReflectionID", -1)]
        )
        if not last:
            return "RF-000001"
        return f"RF-{int(last['ReflectionID'].split('-')[1]) + 1:06d}"

    new_id = generate_reflection_id()

    payload = {
        "ReflectionID": new_id,
        "EmployeeID": user["ID"],
        "empID": user["empID"],
        "Email": email,
        "Name": user["Name"],
        "RoleID": user["RoleID"],
        "ReportingManagerID": user["ReportingManagerID"],
        "PeriodType": period,
        "SelectedDate": selected_dt_datetime,
        "Answers": {
            "Question1": {
                "question": QUESTIONS[period][0],
                "answers": q1_answers,
                "skills": q1_skills,
                "skills_score": q1_skill_scores,
                "sentiment": q1_sentiment
            },
            "Question2": {
                "question": QUESTIONS[period][1],
                "answers": q2_answers,
                "sentiment": q2_sentiment
            },
            "Question3": {
                "question": QUESTIONS[period][2],
                "answers": q3_answers,
                "sentiment": q3_sentiment
            }
        },
        "DateSubmitted": datetime.now().strftime("%Y-%m-%d"),
        "CreatedAt": datetime.utcnow()
    }

    if period == "weekly":
        payload["WeekStart"] = week_start
        payload["WeekEnd"] = week_end

    if period == "monthly":
        payload["MonthName"] = month_name
        payload["Year"] = year_val

    reflection_query = {"Email": email, "PeriodType": period}

    if period == "daily":
        reflection_query["SelectedDate"] = selected_dt_datetime
    elif period == "weekly":
        reflection_query["SelectedDate"] = {"$gte": week_start, "$lte": week_end}
    else:
        first = datetime(year_val, selected_dt_date.month, 1)
        last = datetime(
            year_val,
            selected_dt_date.month,
            calendar.monthrange(year_val, selected_dt_date.month)[1]
        )
        reflection_query["SelectedDate"] = {"$gte": first, "$lte": last}

    docs = list(col.find(reflection_query))

    all_texts = []
    for d in docs:
        ans = d.get("Answers", {})
        for q in ["Question1", "Question2", "Question3"]:
            all_texts.extend(ans.get(q, {}).get("answers", []))

    all_texts.extend(q1_answers + q2_answers + q3_answers)
    payload["mySkills"] = generate_skill_analysis(all_texts)

    col.insert_one(payload)
    index_reflection(payload, QUESTIONS)

    return {
        "status": "success",
        "ReflectionID": new_id,
        "message": "Reflection submitted successfully ✔️"
    }

# -----------------------------
# UPDATE REFLECTION
# -----------------------------
@router.patch("/update")
def update_reflection(
    reflection_id: str = Form(...),
    q1: str = Form(None),
    q2: str = Form(None),
    q3: str = Form(None)
):
    col = get_reflection_collection()
    doc = col.find_one({"ReflectionID": reflection_id})

    if not doc:
        raise HTTPException(404, "Reflection not found")

    # ------------------------------
    # 2-day edit protection
    # ------------------------------
    created_at = doc.get("CreatedAt")
    allowed_until = (created_at + timedelta(days=2)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    if datetime.utcnow() > allowed_until:
        raise HTTPException(
            403,
            "You can edit this reflection only until the end of the next day after submission."
        )

    # ------------------------------
    # Build update block
    # ------------------------------
    update_block = {}

    def update_q(q_key, text):
        if text is None:
            return doc["Answers"][q_key]["answers"]
        answers = text.split(" | ")
        update_block[f"Answers.{q_key}.answers"] = answers
        return answers

    answers_map = {
        "Question1": update_q("Question1", q1),
        "Question2": update_q("Question2", q2),
        "Question3": update_q("Question3", q3),
    }

    # ------------------------------
    # If any field was updated → save to DB + re-index
    # ------------------------------
    if update_block:
        col.update_one({"ReflectionID": reflection_id}, {"$set": update_block})

        # Run FAISS rebuild in background so API responds immediately
        def _bg_rebuild():
            try:
                from app.rag_reflection import rebuild_faiss_index
                rebuild_faiss_index()
            except Exception as ex:
                print(f"[BG] FAISS rebuild error (update): {ex}")
        threading.Thread(target=_bg_rebuild, daemon=True).start()

        return {
            "status": "success",
            "message": "Reflection updated and re-indexed successfully ✔️"
        }

    # ------------------------------
    # No changes were provided
    # ------------------------------
    return {
        "status": "no_change",
        "message": "No updates provided — nothing changed."
    }

# -----------------------------
# REBUILD FAISS (kept here temporarily if needed for admin)
# -----------------------------
@router.post("/rebuild-faiss")
def rebuild_faiss():
    return {
        "status": "success",
        "message": "FAISS rebuild should be handled in RAG module. This endpoint is disabled."
    }

# -----------------------------
# DELETE REFLECTION
# -----------------------------
@router.delete("/delete")
def delete_reflection(reflection_id: str):
    col = get_reflection_collection()
    doc = col.find_one({"ReflectionID": reflection_id})

    if not doc:
        raise HTTPException(404, "Reflection not found")

    created_at = doc.get("CreatedAt")
    allowed_until = (created_at + timedelta(days=2)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    if datetime.utcnow() > allowed_until:
        raise HTTPException(
            403,
            "You can delete this reflection only until the end of the next day after submission."
        )

    col.delete_one({"ReflectionID": reflection_id})

    # Run FAISS rebuild in background so delete responds immediately
    def _bg_rebuild():
        try:
            from app.rag_reflection import rebuild_faiss_index
            rebuild_faiss_index()
        except Exception as ex:
            print(f"[BG] FAISS rebuild error (delete): {ex}")
    threading.Thread(target=_bg_rebuild, daemon=True).start()

    return {
        "status": "success",
        "message": "Reflection deleted successfully"
    }

# -----------------------------
# VIEW SELF REFLECTIONS
# -----------------------------
@router.get("/view")
def view_reflections(email: str, period: str = "daily"):
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT ID FROM employees WHERE EmailID=%s", (email,))
    emp = cur.fetchone()
    cur.close()
    conn.close()

    if not emp:
        raise HTTPException(404, "User not found")

    col = get_reflection_collection()
    records = list(col.find({"EmployeeID": emp["ID"], "PeriodType": period}, {"_id": 0}))
    return {"status": "success", "records": records}

# -----------------------------
# HIERARCHY VIEW
# -----------------------------
@router.get("/hierarchy")
def hierarchy_view(email: str, period: str = "daily"):
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT ID, RoleID, Name FROM employees WHERE EmailID=%s", (email,))
    u = cur.fetchone()
    cur.close()
    conn.close()

    if not u:
        raise HTTPException(404, "User not found")

    col = get_reflection_collection()
    uid = u["ID"]
    role = u["RoleID"]

    if role == 1:  # SBU HEAD
        conn = get_conn()
        cur = conn.cursor(dictionary=True)
        cur.execute("""
            SELECT ID FROM employees 
            WHERE ReportingManagerID=%s AND RoleID=2
        """, (uid,))
        managers = [r["ID"] for r in cur.fetchall()]
        cur.close()
        conn.close()

        team_ids = [uid] + managers

        if managers:
            conn = get_conn()
            cur = conn.cursor(dictionary=True)
            format_str = ",".join(["%s"] * len(managers))
            cur.execute(
                f"SELECT ID FROM employees WHERE ReportingManagerID IN ({format_str})",
                tuple(managers)
            )
            employees = [e["ID"] for e in cur.fetchall()]
            team_ids.extend(employees)
            cur.close()
            conn.close()

        query = {
            "EmployeeID": {"$in": team_ids},
            "PeriodType": period
        }

    elif role == 2:  # MANAGER
        query = {
            "$or": [
                {"EmployeeID": uid},
                {"ReportingManagerID": uid}
            ],
            "PeriodType": period
        }

    else:  # EMPLOYEE
        query = {
            "EmployeeID": uid,
            "PeriodType": period
        }

    records = list(col.find(query, {"_id": 0}))

    duplicates = []

    if role in (1, 2):
        emp_groups = {}
        for rec in records:
            emp_groups.setdefault(rec["EmployeeID"], []).append(rec)

        from difflib import SequenceMatcher

        def text_similarity(a, b):
            return SequenceMatcher(None, a.lower(), b.lower()).ratio()

        for emp_id, refs in emp_groups.items():
            n = len(refs)
            if n < 2:
                continue

            for i in range(n):
                for j in range(i + 1, n):
                    r1 = refs[i]
                    r2 = refs[j]

                    def merge_answers(r):
                        ans = r.get("Answers", {})
                        return " ".join(
                            ans.get("Question1", {}).get("answers", []) +
                            ans.get("Question2", {}).get("answers", []) +
                            ans.get("Question3", {}).get("answers", [])
                        )

                    t1 = merge_answers(r1)
                    t2 = merge_answers(r2)
                    sim = text_similarity(t1, t2)

                    if sim >= 0.88:
                        duplicates.append({
                            "EmployeeID": emp_id,
                            "Name": r1.get("Name"),
                            "Reflection1_Date": r1.get("DateSubmitted"),
                            "Reflection2_Date": r2.get("DateSubmitted"),
                            "Period1": r1.get("PeriodType"),
                            "Period2": r2.get("PeriodType"),
                            "Similarity": round(sim, 3)
                        })

    return {
        "status": "success",
        "records": records,
        "duplicates": duplicates if role in (1, 2) else []
    }

# -----------------------------
# TEAM SKILLS REPORT
# -----------------------------
@router.get("/team_skills")
def team_skills_report(
    email: str = Query(..., description="Manager/SBU/employee email"),
    period: str = Query(..., regex="^(daily|weekly|monthly)$"),
    date_value: str = Query(..., description="daily=YYYY-MM-DD, weekly=YYYY-W##, monthly=YYYY-MM"),
    target_email: str = Query(None, description="Skill report for this employee")
):
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT ID, Name, EmailID, RoleID FROM employees WHERE EmailID=%s",
        (email,)
    )
    u = cur.fetchone()
    cur.close()
    conn.close()

    if not u:
        raise HTTPException(404, "User not found")

    user_id = u["ID"]
    user_role = u["RoleID"]

    team_ids = [user_id]

    conn = get_conn()
    cur = conn.cursor(dictionary=True)

    if user_role == 1:  # SBU HEAD
        cur.execute("""
            SELECT ID FROM employees
            WHERE ReportingManagerID=%s AND RoleID=2
        """, (user_id,))
        managers = [m["ID"] for m in cur.fetchall()]
        team_ids.extend(managers)

        if managers:
            q = "SELECT ID FROM employees WHERE ReportingManagerID IN (%s)" % ",".join(["%s"] * len(managers))
            cur.execute(q, managers)
            employees = [e["ID"] for e in cur.fetchall()]
            team_ids.extend(employees)

    elif user_role == 2:  # MANAGER
        cur.execute(
            "SELECT ID FROM employees WHERE ReportingManagerID=%s",
            (user_id,)
        )
        employees = [e["ID"] for e in cur.fetchall()]
        team_ids.extend(employees)

    cur.close()
    conn.close()

    col = get_reflection_collection()

    try:
        if period == "daily":
            sel_dt = datetime.fromisoformat(date_value).replace(hour=0, minute=0, second=0)
            date_filter = {"SelectedDate": sel_dt}

        elif period == "weekly":
            y, w = date_value.split("-W")
            week_start = date.fromisocalendar(int(y), int(w), 1)
            week_end = week_start + timedelta(days=6)
            date_filter = {
                "SelectedDate": {
                    "$gte": datetime.combine(week_start, datetime.min.time()),
                    "$lte": datetime.combine(week_end, datetime.min.time())
                }
            }

        else:  # monthly
            year, month = map(int, date_value.split("-"))
            first = datetime(year, month, 1)
            last = datetime(year, month, calendar.monthrange(year, month)[1])
            date_filter = {
                "SelectedDate": {"$gte": first, "$lte": last}
            }

    except:
        raise HTTPException(400, "Invalid date_value format")

    team_records = list(
        col.find(
            {
                "EmployeeID": {"$in": team_ids},
                "PeriodType": period,
                **date_filter
            },
            {"_id": 0}
        )
    )

    if not team_records:
        return {
            "status": "empty",
            "message": "No reflections found for this period",
            "skills": None
        }

    skill_output = {}

    for member_id in set([r["EmployeeID"] for r in team_records]):
        member_docs = [doc for doc in team_records if doc["EmployeeID"] == member_id]
        all_texts = []
        for d in member_docs:
            answers = d.get("Answers", {})
            for q in ["Question1", "Question2", "Question3"]:
                all_texts.extend(answers.get(q, {}).get("answers", []))

        analysis = generate_skill_analysis(all_texts)

        conn = get_conn()
        cur = conn.cursor(dictionary=True)
        cur.execute(
            "SELECT Name, EmailID FROM employees WHERE ID=%s",
            (member_id,)
        )
        member = cur.fetchone()
        cur.close()
        conn.close()

        skill_output[member_id] = {
            "name": member["Name"],
            "email": member["EmailID"],
            "total_reflections": len(member_docs),
            "skills": analysis
        }

    if target_email:
        for m in skill_output.values():
            if m["email"] == target_email:
                return {
                    "status": "success",
                    "period": period,
                    "date_value": date_value,
                    "skills": m
                }
        return {
            "status": "empty",
            "message": "No skills found for this employee",
            "skills": None
        }

    return {
        "status": "success",
        "period": period,
        "date_value": date_value,
        "team_members": skill_output
    }

# -----------------------------
# DISABLED MANUAL ADD
# -----------------------------
@router.post("/add_answer")
def disabled_add_answer():
    return {"status": "blocked", "message": "Manual answer updates disabled. Use /submit instead."}

# -----------------------------
# REMINDER
# -----------------------------
@router.get("/reminder")
def reflection_reminder(
    email: str = Query(...),
    period: str = Query(..., regex="^(daily|weekly|monthly)$"),
    selected_date: str = Query(...)
):
    col = get_reflection_collection()

    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT Name FROM employees WHERE EmailID=%s", (email,))
    user = cur.fetchone()
    cur.close()
    conn.close()

    if not user:
        raise HTTPException(404, "User not found")

    user_name = user["Name"]

    if period == "daily":
        try:
            today = datetime.fromisoformat(selected_date).date()
        except:
            raise HTTPException(400, "Daily format must be YYYY-MM-DD")

        # FIX: Skip Sunday - Monday shows Saturday's plans (2 days back)
        if today.weekday() == 0:      # Monday -> skip Sunday, go to Saturday
            prev_date = today - timedelta(days=2)
            period_text = "last Saturday"
        elif today.weekday() == 6:    # Sunday -> show Saturday
            prev_date = today - timedelta(days=1)
            period_text = "yesterday (Saturday)"
        else:
            prev_date = today - timedelta(days=1)
            period_text = "yesterday"

        prev_dt = datetime.combine(prev_date, datetime.min.time())

        query = {
            "Email": email,
            "PeriodType": "daily",
            "SelectedDate": prev_dt
        }

    elif period == "weekly":
        if "-W" not in selected_date:
            raise HTTPException(400, "Weekly format must be YYYY-W##")

        try:
            year, week = selected_date.split("-W")
            year = int(year)
            week = int(week)
        except:
            raise HTTPException(400, "Invalid weekly format")

        curr_week_start = date.fromisocalendar(year, week, 1)
        prev_week_start = curr_week_start - timedelta(days=7)
        prev_dt = datetime.combine(prev_week_start, datetime.min.time())

        query = {
            "Email": email,
            "PeriodType": "weekly",
            "SelectedDate": prev_dt
        }
        period_text = "last week"

    else:  # monthly
        try:
            year, month = map(int, selected_date.split("-"))
        except:
            raise HTTPException(400, "Monthly format must be YYYY-MM")

        if month == 1:
            prev_year = year - 1
            prev_month = 12
        else:
            prev_year = year
            prev_month = month - 1

        prev_start = datetime(prev_year, prev_month, 1)
        last_day = calendar.monthrange(prev_year, prev_month)[1]
        prev_end = datetime(prev_year, prev_month, last_day)

        query = {
            "Email": email,
            "PeriodType": "monthly",
            "SelectedDate": {
                "$gte": prev_start,
                "$lte": prev_end
            }
        }
        period_text = "last month"

    prev_ref = col.find_one(query)

    if not prev_ref:
        return {
            "status": "empty",
            "hasReminder": False,
            "message": "No previous reflection found"
        }

    q3 = prev_ref.get("Answers", {}).get("Question3", {}).get("answers", [])

    msg = f"Hey {user_name}, here is what you planned {period_text}:"

    return {
        "status": "success",
        "hasReminder": True,
        "userMessage": msg,
        "previousPlans": q3
    }

# -----------------------------
# MISSING REFLECTIONS REPORT
# -----------------------------
@router.get("/missing")
def missing_reflections(
    email: str = Query(...),
    period: str = Query(..., regex="^(daily|weekly|monthly)$"),
    date_value: str = Query(..., description="daily=YYYY-MM-DD, weekly=YYYY-W##, monthly=YYYY-MM")
):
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
    role = user["RoleID"]

    if role == 3:
        return {
            "status": "forbidden",
            "message": "Only Managers / SBU Heads can view missing reflections"
        }

    team_ids = []

    conn = get_conn()
    cur = conn.cursor(dictionary=True)

    if role == 1:  # SBU HEAD
        team_ids.append(user_id)

        cur.execute(
            "SELECT ID FROM employees WHERE ReportingManagerID=%s AND RoleID=2",
            (user_id,)
        )
        managers = [m["ID"] for m in cur.fetchall()]
        team_ids.extend(managers)

        if managers:
            placeholders = ",".join(["%s"] * len(managers))
            cur.execute(
                f"SELECT ID FROM employees WHERE ReportingManagerID IN ({placeholders})",
                tuple(managers)
            )
            members = [m["ID"] for m in cur.fetchall()]
            team_ids.extend(members)

    elif role == 2:  # MANAGER
        cur.execute(
            "SELECT ID FROM employees WHERE ID=%s OR ReportingManagerID=%s",
            (user_id, user_id)
        )
        team_ids = [r["ID"] for r in cur.fetchall()]

    cur.close()
    conn.close()

    team_ids = list(set(team_ids))
    total_count = len(team_ids)

    if period == "daily":
        sel_dt = datetime.fromisoformat(date_value).replace(hour=0, minute=0, second=0)
        date_filter = {"SelectedDate": sel_dt}

    elif period == "weekly":
        y, w = date_value.split("-W")
        week_start = date.fromisocalendar(int(y), int(w), 1)
        week_end = week_start + timedelta(days=6)
        date_filter = {
            "SelectedDate": {
                "$gte": datetime.combine(week_start, datetime.min.time()),
                "$lte": datetime.combine(week_end, datetime.min.time())
            }
        }

    else:  # monthly
        y, m = map(int, date_value.split("-"))
        first = datetime(y, m, 1)
        last = datetime(y, m, calendar.monthrange(y, m)[1])
        date_filter = {"SelectedDate": {"$gte": first, "$lte": last}}

    col = get_reflection_collection()
    submitted_docs = list(
        col.find({
            "EmployeeID": {"$in": team_ids},
            "PeriodType": period,
            **date_filter
        })
    )

    submitted_ids = {d["EmployeeID"] for d in submitted_docs}
    submitted_count = len(submitted_ids)

    missing_ids = [tid for tid in team_ids if tid not in submitted_ids]

    missing_users = []
    if missing_ids:
        conn = get_conn()
        cur = conn.cursor(dictionary=True)
        placeholders = ",".join(["%s"] * len(missing_ids))
        cur.execute(
            f"""
            SELECT empID, Name, EmailID
            FROM employees
            WHERE ID IN ({placeholders})
            ORDER BY Name
            """,
            tuple(missing_ids)
        )
        missing_users = cur.fetchall()
        cur.close()
        conn.close()

    return {
        "status": "success",
        "period": period,
        "date_value": date_value,
        "total_count": total_count,
        "submitted_count": submitted_count,
        "missing_count": len(missing_users),
        "missing_employees": missing_users
    }