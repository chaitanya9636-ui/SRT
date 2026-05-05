# ml/ml_pipeline.py
from datetime import datetime, timedelta
import pytz
from groq import Groq

from app.db import get_reflection_collection, get_ml_reports_collection
from app.config import GROQ_API_KEY, GROQ_MODEL

# Groq client (replaces Ollama)
_groq_client = None

def _get_groq_client():
    global _groq_client
    if _groq_client is None:
        _groq_client = Groq(api_key=GROQ_API_KEY)
    return _groq_client

IST = pytz.timezone("Asia/Kolkata")

# =====================================================
# Convert datetime to IST and remove timezone (store clean in DB)
# =====================================================
def to_ist_naive(dt):
    """
    Convert aware/UTC datetime to IST and remove tzinfo
    so MongoDB stores exact IST date (no UTC shift).
    """
    if dt.tzinfo is None:
        dt = pytz.utc.localize(dt)
    ist_dt = dt.astimezone(IST)
    return ist_dt.replace(tzinfo=None)


# =====================================================
# AI Rephrase
# =====================================================
def ai_summary(text, label):
    prompt = f"""
Rewrite employee reflections professionally in first person.

Rules:
- First person (I / My)
- Smooth meaningful summary
- No extra info
- No lost detail

Period: {label}

Text:
{text}

Return only rewritten summary.
"""

    try:
        response = _get_groq_client().chat.completions.create(
            model=GROQ_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.5,
            max_tokens=1024,
            stream=False,
        )
        return response.choices[0].message.content.strip()
    except Exception as e:
        print("AI ERROR:", e)

    return "Unable to generate summary."


# =====================================================
# DAILY SUMMARY  (Scheduler Calls This)
# 🔥 FILTER BY CreatedAt (SUBMIT DATE)
# 🔥 GROUP BY SelectedDate (WORK DATE)
# =====================================================
def run_daily_summary():
    print("🚀 Running DAILY ML Summary Pipeline...")

    now = datetime.now(IST)

    # 🔥 SUBMIT DATE WINDOW (CreatedAt) in IST
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)

    _run_pipeline_common(start, end, "daily", use_created_at=True)

    print("✅ Daily Summary Completed")


# =====================================================
# WEEKLY / MONTHLY  (Scheduler Calls This)
# - Filter by SelectedDate
# - DO NOT GROUP BY DATE
# - ONE REPORT ONLY
# =====================================================
def run_pipeline_for_period(start, end, label):
    print(f"🚀 Running {label.upper()} ML Summary Pipeline...")

    result = _run_pipeline_common(start, end, label, use_created_at=False)

    print(f"✅ {label.capitalize()} Summary Completed")

    return result


# =====================================================
# Common Logic
# - DAILY   : filter by CreatedAt, GROUP BY SelectedDate → multiple reports
# - WEEKLY  : filter by SelectedDate, NO GROUPING → ONE report
# - MONTHLY : filter by SelectedDate, NO GROUPING → ONE report
# - ALL DATES STORED IN IST (NOT UTC)
# =====================================================
def _run_pipeline_common(start, end, label, use_created_at=False):
    reflections_col = get_reflection_collection()
    reports_col = get_ml_reports_collection()

    users = reflections_col.distinct("Email")
    report_ids = []

    for email in users:

        # =================================================
        # 1️⃣ FETCH REFLECTIONS
        # =================================================
        if use_created_at:
            # 🔥 DAILY → filter by submit date (CreatedAt)
            docs = list(reflections_col.find({
                "Email": email,
                "CreatedAt": {"$gte": start, "$lt": end}
            }))
        else:
            # 🔥 WEEKLY / MONTHLY → filter by work date (SelectedDate)
            docs = list(reflections_col.find({
                "Email": email,
                "SelectedDate": {"$gte": start, "$lt": end}
            }))

        if not docs:
            continue

        # =================================================
        # DAILY → GROUP BY SelectedDate (ONE PER DAY)
        # =================================================
        if label == "daily":
            grouped = {}

            for d in docs:
                sel_date = d.get("SelectedDate")
                if not sel_date:
                    continue

                # Normalize to date (IST)
                key = sel_date.replace(hour=0, minute=0, second=0, microsecond=0)

                if key not in grouped:
                    grouped[key] = []

                # Collect answers
                answers = []
                a = d.get("Answers", {})

                for q in ["Question1", "Question2", "Question3"]:
                    if isinstance(a.get(q), dict):
                        answers.extend(a[q].get("answers", []))
                    elif isinstance(a.get(q), str):
                        answers.append(a[q])

                combined = " ".join(answers).strip()
                if combined:
                    grouped[key].append(combined)

            # ONE REPORT PER DAY
            for sel_date, texts in grouped.items():
                if not texts:
                    summary_text = "No reflections found for this date."
                else:
                    combined_text = "\n".join(texts)
                    summary_text = ai_summary(combined_text, label)

                doc = {
                    "email": email,
                    "label": "daily",
                    "selected_date": to_ist_naive(sel_date),   # 🔥 IST STORED
                    "summary": {
                        "summary_text": summary_text
                    },
                    "generated_at": to_ist_naive(datetime.utcnow())
                }

                inserted = reports_col.insert_one(doc)
                report_ids.append(str(inserted.inserted_id))

                print(f"📌 Daily summary stored for {email} on {sel_date.date()}")

        # =================================================
        # WEEKLY / MONTHLY → ONE COMBINED REPORT ONLY
        # =====================================================
        else:
            all_texts = []

            for d in docs:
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

            if not all_texts:
                continue

            combined_text = "\n".join(all_texts)
            summary_text = ai_summary(combined_text, label)

            doc = {
                "email": email,
                "label": label,   # weekly / monthly
                "week_start": to_ist_naive(start),   # 🔥 IST STORED (MONDAY)
                "week_end": to_ist_naive(end),       # 🔥 IST STORED (SATURDAY)
                "summary": {
                    "summary_text": summary_text
                },
                "generated_at": to_ist_naive(datetime.utcnow())
            }

            inserted = reports_col.insert_one(doc)
            report_ids.append(str(inserted.inserted_id))

            print(
                f"📌 {label.capitalize()} summary stored for {email} "
                f"({start.date()} → {end.date()})"
            )

    return {"report_ids": report_ids}