# ml/reports_api.py
# =====================================================================
# SMART REPORT API — Get-Or-Generate Logic
#
# RULE: Every mode (weekly / monthly / custom) generates exactly
#       ONE combined summary for the selected period.
#       Daily separate cards are NEVER shown here.
#
# /get-or-generate  (POST)
#   1. Resolve date range
#   2. Check DB for existing report
#      - Complete period + exists  → return cached
#      - Incomplete period         → upsert with fresh data up to yesterday
#      - Not found                 → AI generate → save → return
#
# /fetch            (GET)  — kept for render-document / word view
# /render-document  (POST) — word doc view
# /download-pdf     (POST)
# /generate-share-link (POST)
# /shared           (GET)
# =====================================================================

from fastapi import APIRouter, HTTPException
from datetime import datetime, timedelta, date
from pydantic import BaseModel
from typing import Optional, List
import calendar as cal_module
import pytz, json, base64, uuid, threading

from app.db import get_reflection_collection, get_ml_reports_collection
from app.config import GROQ_API_KEY, GROQ_MODEL, DOC_AI_MODEL
from groq import Groq
from fastapi.responses import FileResponse
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Table, TableStyle, Spacer
from reportlab.lib import colors
from reportlab.lib.units import mm

router = APIRouter(prefix="/api/reports", tags=["Reports"])
IST = pytz.timezone("Asia/Kolkata")

# ── Groq client ──────────────────────────────────────────────────────
_groq_client = None
def _get_groq():
    global _groq_client
    if _groq_client is None:
        _groq_client = Groq(api_key=GROQ_API_KEY)
    return _groq_client

# ── In-memory share store (UUID → HTML) ──────────────────────────────
_share_store: dict = {}
_share_lock = threading.Lock()


# =====================================================================
# REQUEST MODEL
# =====================================================================
class GetOrGenerateRequest(BaseModel):
    email:       str
    period:      str                    # weekly | monthly | custom
    week:        Optional[str] = None   # "2025-W10"
    month:       Optional[str] = None   # "2025-03"
    start_date:  Optional[str] = None   # "2025-01-01"
    end_date:    Optional[str] = None   # "2025-01-15"


# =====================================================================
# HELPERS
# =====================================================================
def _to_ist_naive(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = pytz.utc.localize(dt)
    return dt.astimezone(IST).replace(tzinfo=None)


def _resolve_range(payload: GetOrGenerateRequest):
    """
    Returns (start, end, label, is_complete)

    start / end  → IST-naive datetime
    is_complete  → False while the period is still ongoing (upsert each call)
    """
    now_ist   = datetime.now(IST).replace(tzinfo=None)
    today     = now_ist.date()
    yesterday = today - timedelta(days=1)

    # ── WEEKLY ──────────────────────────────────────────────────────
    if payload.period == "weekly":
        if not payload.week:
            raise HTTPException(400, "Provide 'week' as YYYY-WNN e.g. 2025-W10")
        try:
            y, w   = payload.week.split("-W")
            monday   = date.fromisocalendar(int(y), int(w), 1)
            saturday = monday + timedelta(days=5)
        except Exception:
            raise HTTPException(400, "Invalid week format")

        start = datetime(monday.year, monday.month, monday.day, 0, 0, 0)

        if today <= saturday:                          # week not yet complete
            eff_end = min(yesterday, saturday)
            if eff_end < monday:
                raise HTTPException(404,
                    "No data yet for this week — reflections start from Monday")
            end         = datetime(eff_end.year, eff_end.month, eff_end.day, 23, 59, 59)
            is_complete = False
        else:
            end         = datetime(saturday.year, saturday.month, saturday.day, 23, 59, 59)
            is_complete = True

        return start, end, "weekly", is_complete

    # ── MONTHLY ─────────────────────────────────────────────────────
    elif payload.period == "monthly":
        if not payload.month:
            raise HTTPException(400, "Provide 'month' as YYYY-MM e.g. 2025-03")
        try:
            y, m      = map(int, payload.month.split("-"))
            last_num  = cal_module.monthrange(y, m)[1]
            month_start = date(y, m, 1)
            month_end   = date(y, m, last_num)
        except Exception:
            raise HTTPException(400, "Invalid month format")

        start = datetime(y, m, 1, 0, 0, 0)

        if today <= month_end:
            eff_end = min(yesterday, month_end)
            if eff_end < month_start:
                raise HTTPException(404, "No data yet for this month")
            end         = datetime(eff_end.year, eff_end.month, eff_end.day, 23, 59, 59)
            is_complete = False
        else:
            end         = datetime(y, m, last_num, 23, 59, 59)
            is_complete = True

        return start, end, "monthly", is_complete

    # ── CUSTOM ──────────────────────────────────────────────────────
    elif payload.period == "custom":
        if not payload.start_date or not payload.end_date:
            raise HTTPException(400, "Provide start_date and end_date for custom period")
        try:
            s = datetime.fromisoformat(payload.start_date).replace(
                    hour=0, minute=0, second=0, microsecond=0)
            e = datetime.fromisoformat(payload.end_date).replace(
                    hour=23, minute=59, second=59, microsecond=999999)
        except Exception:
            raise HTTPException(400, "Invalid date format. Use YYYY-MM-DD")
        if s > e:
            raise HTTPException(400, "start_date must be before end_date")
        # Custom is always treated as complete
        return s, e, "custom", True

    else:
        raise HTTPException(400, "Invalid period. Use: weekly | monthly | custom")


def _fetch_reflections(email: str, start: datetime, end: datetime) -> list:
    col = get_reflection_collection()
    return list(col.find({
        "Email":        email,
        "SelectedDate": {"$gte": start, "$lte": end}
    }))


def _collect_all_text(docs: list) -> str:
    """
    Combine ALL reflection answers across all dates into one text blob.
    No per-day grouping — we always want a single combined summary.
    """
    all_texts = []
    for d in sorted(docs, key=lambda x: x.get("SelectedDate", datetime.min)):
        answers = []
        a = d.get("Answers", {})
        for q in ["Question1", "Question2", "Question3"]:
            if isinstance(a.get(q), dict):
                answers.extend(a[q].get("answers", []))
            elif isinstance(a.get(q), str):
                answers.append(a[q])
        combined = " ".join(answers).strip()
        if combined:
            all_texts.append(combined)
    return "\n".join(all_texts)


def _ai_summary(text: str, label: str) -> str:
    prompt = f"""Rewrite these employee reflections as one professional, first-person narrative summary.

Rules:
- First person (I / My)
- Single flowing paragraph — NOT bullet points
- Preserve all real details
- No made-up information
- Period type: {label}

Reflections:
{text}

Return ONLY the final summary paragraph."""
    try:
        resp = _get_groq().chat.completions.create(
            model=GROQ_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.5,
            max_tokens=1024,
        )
        return resp.choices[0].message.content.strip()
    except Exception as e:
        print("AI summary error:", e)
    return "Unable to generate summary."


def _format_report(d: dict) -> dict:
    """Serialize a DB doc → frontend dict"""
    return {
        "report_id":     str(d["_id"]),
        "label":         d.get("label"),
        "week_start":    d.get("week_start"),
        "week_end":      d.get("week_end"),
        "selected_date": d.get("selected_date"),
        "summary":       d["summary"]["summary_text"],
        "generated_at":  d.get("generated_at"),
        "data_up_to":    d.get("data_up_to"),
        "is_complete":   d.get("is_complete", True),
    }


# =====================================================================
# MAIN ENDPOINT:  POST /get-or-generate
#
# Always returns EXACTLY ONE report per call (one combined summary).
# =====================================================================
@router.post("/get-or-generate")
def get_or_generate(payload: GetOrGenerateRequest):
    start, end, label, is_complete = _resolve_range(payload)
    coll = get_ml_reports_collection()

    # ── 1. Look up existing report ───────────────────────────────────
    # Exact range match — different end dates = different reports
    existing = coll.find_one({
        "email":      payload.email,
        "label":      label,
        "week_start": start,
        "week_end":   end,
    })

    # ── 2. Complete period AND cached → return immediately ───────────
    if is_complete and existing:
        return {
            "status":      "cached",
            "email":       payload.email,
            "label":       label,
            "is_complete": True,
            "reports":     [_format_report(existing)],
        }

    # ── 3. Fetch reflections ─────────────────────────────────────────
    docs = _fetch_reflections(payload.email, start, end)
    if not docs:
        raise HTTPException(404,
            "No reflections found for this period. "
            "Please submit daily reflections first.")

    combined_text = _collect_all_text(docs)
    if not combined_text.strip():
        raise HTTPException(404, "No valid reflection answers found.")

    # ── 4. AI generate ONE summary ───────────────────────────────────
    summary_text = _ai_summary(combined_text, label)

    doc = {
        "email":        payload.email,
        "label":        label,
        "week_start":   start,    # used as unique key & for /fetch overlap query
        "week_end":     end,
        "summary":      {"summary_text": summary_text},
        "generated_at": _to_ist_naive(datetime.utcnow()),
        "data_up_to":   end,
        "is_complete":  is_complete,
    }

    # ── 5. Upsert (incomplete) or Insert (new) ───────────────────────
    if existing and not is_complete:
        # Refresh existing doc with fresh data
        coll.replace_one({"_id": existing["_id"]}, doc)
        doc["_id"] = existing["_id"]
        status_str = "updated"
    else:
        result     = coll.insert_one(doc)
        doc["_id"] = result.inserted_id
        status_str = "generated"

    return {
        "status":      status_str,
        "email":       payload.email,
        "label":       label,
        "is_complete": is_complete,
        "data_up_to":  end.strftime("%d %b %Y") if not is_complete else None,
        "reports":     [_format_report(doc)],
    }


# =====================================================================
# FETCH  (kept for render-document / word view)
# =====================================================================
@router.get("/fetch")
def fetch_existing(email: str, start_date: str, end_date: str):
    coll = get_ml_reports_collection()

    def parse(dt):
        if dt.endswith("Z"):
            dt = dt[:-1]
        return datetime.fromisoformat(dt)

    try:
        start = parse(start_date)
        end   = parse(end_date)
    except Exception:
        raise HTTPException(400, "Invalid date format")

    docs = list(coll.find({
        "email":      email,
        "label":      {"$in": ["weekly", "monthly", "custom"]},
        "week_start": {"$lte": end},
        "week_end":   {"$gte": start},
    }).sort("week_start", 1))

    if docs:
        return {
            "email":   email,
            "count":   len(docs),
            "reports": [_format_report(d) for d in docs],
        }

    # Fallback: daily (scheduler-generated)
    daily = list(coll.find({
        "email":         email,
        "label":         "daily",
        "selected_date": {"$gte": start, "$lte": end},
    }).sort("selected_date", 1))

    if daily:
        return {
            "email":   email,
            "count":   len(daily),
            "reports": [_format_report(d) for d in daily],
        }

    raise HTTPException(404, "No reports found for selected range")


# =====================================================================
# RENDER-DOCUMENT  (Word-style view)
# =====================================================================
@router.post("/render-document")
def render_document(payload: dict):
    email = payload["email"]

    def _parse_dt(s):
        s = str(s).replace("Z", "").replace("+00:00", "")
        # Remove fractional seconds beyond 6 digits
        if "." in s:
            parts = s.split(".")
            s = parts[0] + "." + parts[1][:6]
        return datetime.fromisoformat(s)

    start = _parse_dt(payload["start"])
    end   = _parse_dt(payload["end"])

    coll = get_ml_reports_collection()

    # Try exact match first (truncated to second)
    start_trunc = start.replace(microsecond=0)
    end_trunc   = end.replace(microsecond=0)

    docs = list(coll.find({
        "email": email,
        "$expr": {
            "$and": [
                {"$eq": [{"$dateToString": {"format": "%Y-%m-%dT%H:%M", "date": "$week_start"}},
                          start_trunc.strftime("%Y-%m-%dT%H:%M")]},
                {"$eq": [{"$dateToString": {"format": "%Y-%m-%dT%H:%M", "date": "$week_end"}},
                          end_trunc.strftime("%Y-%m-%dT%H:%M")]},
            ]
        }
    }))

    # Fallback: find closest overlap within ±1 minute
    if not docs:
        tolerance = timedelta(minutes=2)
        docs = list(coll.find({
            "email":      email,
            "week_start": {"$gte": start - tolerance, "$lte": start + tolerance},
        }))

    # Fallback: any report with week_start >= start and week_end <= end
    if not docs:
        docs = list(coll.find({
            "email":      email,
            "week_start": {"$gte": start - timedelta(days=1)},
            "week_end":   {"$lte": end   + timedelta(days=1)},
        }).sort("generated_at", -1).limit(1))

    if not docs:
        raise HTTPException(404, "No reports found. Generate report first.")

    combined_text  = "\n".join([d["summary"]["summary_text"] for d in docs])
    employee       = email
    generated_date = datetime.utcnow().strftime("%d %b %Y")
    label = docs[0].get("label", "custom")
    if label == "weekly":
        period_text = f"Week: {start.strftime('%d %b %Y')} — {end.strftime('%d %b %Y')}"
    elif label == "monthly":
        period_text = start.strftime("%B %Y")
    else:
        period_text = f"Custom: {start.strftime('%d %b %Y')} — {end.strftime('%d %b %Y')}"
    

    analysis_prompt = f"""Analyse employee reflection text and classify into 4 categories.

Return STRICTLY as JSON (no markdown, no extra text):
{{
  "achievements": ["..."],
  "learnings": ["..."],
  "challenges": ["..."],
  "upcoming": ["..."]
}}

Content:
{combined_text}"""

    try:
        resp = _get_groq().chat.completions.create(
            model=GROQ_MODEL,
            messages=[{"role": "user", "content": analysis_prompt}],
            temperature=0.3,
            max_tokens=1024,
        )
        raw = resp.choices[0].message.content.strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        parsed       = json.loads(raw.strip())
        achievements = parsed.get("achievements", [])
        learnings    = parsed.get("learnings",    [])
        challenges   = parsed.get("challenges",   [])
        upcoming     = parsed.get("upcoming",     [])
    except Exception as e:
        print("AI classify error:", e)
        raise HTTPException(500, "Failed to analyse report content")

    ai_short_summary = docs[0]["summary"]["summary_text"]

    def bullet_list(items):
        if not items:
            return "<li>No data available.</li>"
        return "".join(f"<li>{item}</li>" for item in items if str(item).strip())

    html_content = f"""
<div class="doc-page">
  <h1>Employee Reflection Report</h1>

  <table class="report-table" style="margin-bottom:20px">
    <tr><td class="doc-label">Employee</td><td>{employee}</td></tr>
    <tr><td class="doc-label">Period</td><td>{period_text}</td></tr>
    <tr><td class="doc-label">Generated Date</td><td>{generated_date}</td></tr>
  </table>

  <h2>AI Summary</h2>
  <p>{ai_short_summary}</p>

  <h2>Achievements</h2>
  <table class="report-table">
    <tr><th>What was accomplished</th></tr>
    <tr><td><ul style="margin:0;padding-left:20px">{bullet_list(achievements)}</ul></td></tr>
  </table>

  <h2>Learnings</h2>
  <table class="report-table">
    <tr><th>What was learned</th></tr>
    <tr><td><ul style="margin:0;padding-left:20px">{bullet_list(learnings)}</ul></td></tr>
  </table>

  <h2>Challenges</h2>
  <table class="report-table">
    <tr><th>Challenges faced</th></tr>
    <tr><td><ul style="margin:0;padding-left:20px">{bullet_list(challenges)}</ul></td></tr>
  </table>

  <h2>Upcoming Plans</h2>
  <table class="report-table">
    <tr><th>What's planned next</th></tr>
    <tr><td><ul style="margin:0;padding-left:20px">{bullet_list(upcoming)}</ul></td></tr>
  </table>
</div>"""

    return {"html": html_content}


# =====================================================================
# DOWNLOAD PDF
# =====================================================================
@router.post("/download-pdf")
def download_report_pdf(payload: dict):
    import re, tempfile

    html_text = payload.get("html")
    if not html_text:
        raise HTTPException(400, "No HTML content received")

    tmp       = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
    file_path = tmp.name
    tmp.close()

    doc_rl = SimpleDocTemplate(
        file_path, pagesize=A4,
        rightMargin=15*mm, leftMargin=15*mm,
        topMargin=15*mm, bottomMargin=15*mm,
    )
    styles  = getSampleStyleSheet()
    content = []

    def P(text): return Paragraph(str(text), styles["Normal"])
    def clean(t): return re.sub("<[^<]+?>", "", str(t)).strip()

    # ── Extract meta fields from table: <td class="doc-label">KEY</td><td>VALUE</td>
    def extract_meta(label):
        m = re.search(
            rf'<td[^>]*class="doc-label"[^>]*>\s*{re.escape(label)}\s*</td>\s*<td[^>]*>(.*?)</td>',
            html_text, re.S | re.I
        )
        if m:
            val = clean(m.group(1))
            return val if val else "N/A"
        return "N/A"

    # ── Extract AI summary paragraph
    def extract_summary():
        m = re.search(r'<h2[^>]*>AI Summary</h2>\s*<p[^>]*>(.*?)</p>', html_text, re.S | re.I)
        return clean(m.group(1)) if m else ""

    # ── Extract bullet list items under each section heading
    def extract_section_items(heading):
        # Find the <h2> heading, then the next <ul>
        m = re.search(
            rf'<h2[^>]*>{re.escape(heading)}[^<]*</h2>.*?<ul[^>]*>(.*?)</ul>',
            html_text, re.S | re.I
        )
        if not m:
            return ["No data available."]
        raw_items = re.findall(r'<li[^>]*>(.*?)</li>', m.group(1), re.S | re.I)
        items = [clean(i) for i in raw_items if clean(i) and clean(i) != "No data available."]
        return items if items else ["No data available."]

    content.append(Paragraph("Employee Reflection Report", styles["Title"]))
    content.append(Spacer(1, 12))

    employee_val = extract_meta("Employee")
    period_val   = extract_meta("Period")
    date_val     = extract_meta("Generated Date")

    meta = Table(
        [[P("<b>Employee</b>"),      P(employee_val)],
         [P("<b>Period</b>"),        P(period_val)],
         [P("<b>Generated Date</b>"),P(date_val)]],
        colWidths=[50*mm, 120*mm]
    )
    meta.setStyle(TableStyle([
        ("GRID",         (0,0), (-1,-1), 1, colors.black),
        ("VALIGN",       (0,0), (-1,-1), "TOP"),
        ("LEFTPADDING",  (0,0), (-1,-1), 6),
        ("RIGHTPADDING", (0,0), (-1,-1), 6),
        ("TOPPADDING",   (0,0), (-1,-1), 6),
        ("BOTTOMPADDING",(0,0), (-1,-1), 6),
    ]))
    content.append(meta)
    content.append(Spacer(1, 12))

    summary_text = extract_summary()
    if summary_text:
        content.append(Paragraph("<b>AI Summary</b>", styles["Heading3"]))
        content.append(Paragraph(summary_text, styles["Normal"]))
        content.append(Spacer(1, 12))

    section_map = {
        "Achievements": "Achievements",
        "Learnings":    "Learnings",
        "Challenges":   "Challenges",
        "Upcoming Plans": "Upcoming Plans",
    }

    for heading, display in section_map.items():
        items = extract_section_items(heading)
        rows  = [[P("<b>Section</b>"), P("<b>Details</b>")]]
        for item in items:
            rows.append([P(display if item == items[0] else ""), P(item)])

        t = Table(rows, colWidths=[50*mm, 120*mm], repeatRows=1)
        t.setStyle(TableStyle([
            ("GRID",         (0,0), (-1,-1), 1, colors.black),
            ("BACKGROUND",   (0,0), (-1,0), colors.whitesmoke),
            ("VALIGN",       (0,0), (-1,-1), "TOP"),
            ("LEFTPADDING",  (0,0), (-1,-1), 6),
            ("RIGHTPADDING", (0,0), (-1,-1), 6),
            ("TOPPADDING",   (0,0), (-1,-1), 6),
            ("BOTTOMPADDING",(0,0), (-1,-1), 6),
        ]))
        content.append(t)
        content.append(Spacer(1, 12))

    doc_rl.build(content)
    return FileResponse(path=file_path, filename="Employee_Report.pdf",
                        media_type="application/pdf")


# =====================================================================
# SHARE LINK
# =====================================================================
@router.post("/generate-share-link")
def generate_share_link(payload: dict):
    html     = payload.get("html")
    employee = payload.get("employee")
    period   = payload.get("period")

    if not html or not employee or not period:
        raise HTTPException(400, "html, employee and period required")

    token = str(uuid.uuid4())
    with _share_lock:
        _share_store[token] = {"html": html, "employee": employee, "period": period}

    def _expire():
        import time; time.sleep(86400)
        with _share_lock:
            _share_store.pop(token, None)
    threading.Thread(target=_expire, daemon=True).start()

    return {"share_link": f"http://localhost:8009/api/reports/shared?token={token}"}


@router.get("/shared")
def download_shared_pdf(token: str):
    with _share_lock:
        entry = _share_store.get(token)
    if not entry:
        raise HTTPException(404, "Share link expired or invalid")
    return download_report_pdf({"html": entry["html"]})


# =====================================================================
# MISC
# =====================================================================
@router.get("/debug")
def debug_reports(email: str):
    coll = get_ml_reports_collection()
    docs = list(coll.find(
        {"email": email},
        {"_id": 0, "label": 1, "week_start": 1, "week_end": 1, "generated_at": 1},
    ))
    return {"count": len(docs), "reports": docs}


@router.get("/latest")
def get_latest_report(email: str, label: str):
    coll = get_ml_reports_collection()
    doc  = coll.find_one({"email": email, "label": label},
                         sort=[("generated_at", -1)])
    if not doc:
        raise HTTPException(404, "No report available")
    return _format_report(doc)


@router.get("/{report_id}")
def get_report(report_id: str):
    from bson import ObjectId
    coll = get_ml_reports_collection()
    try:
        doc = coll.find_one({"_id": ObjectId(report_id)})
    except Exception:
        raise HTTPException(400, "Invalid report id")
    if not doc:
        raise HTTPException(404, "Report not found")
    return _format_report(doc)