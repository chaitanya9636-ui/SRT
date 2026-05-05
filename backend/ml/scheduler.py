# ml/scheduler.py

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from datetime import datetime, timedelta
import pytz
import logging

from ml.ml_pipeline import run_daily_summary, run_pipeline_for_period

logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")


def start_scheduler(app):
    scheduler = BackgroundScheduler(timezone=IST)

    logger.info("🔔 Scheduler Started in PRODUCTION MODE")

    # =========================================================
    # DAILY SUMMARY
    # Runs Everyday Night 12:05 AM (IST)
    # =========================================================
    scheduler.add_job(
        func=_run_daily,
        trigger=CronTrigger(hour=0, minute=5),
        id="daily_summary",
        replace_existing=True,
        max_instances=1,
        misfire_grace_time=3600,
    )
#     scheduler.add_job(
#     func=_run_daily,
#     trigger=CronTrigger(minute="*/2"),   # ✅ Every 2 minutes
#     id="daily_summary",
#     replace_existing=True,
#     max_instances=1,
#     misfire_grace_time=3600,
# )

    # =========================================================
    # WEEKLY SUMMARY
    # Runs Every Monday 02:30 AM (IST)
    # Generates PREVIOUS FULL WEEK (Mon–Sun)
    # =========================================================
    scheduler.add_job(
        func=_run_weekly,
        trigger=CronTrigger(day_of_week="mon", hour=2, minute=30),
        id="weekly_summary",
        replace_existing=True,
        max_instances=1,
        misfire_grace_time=3600,
    )
    # scheduler.add_job(
    #     func=_run_weekly,
    #     trigger=CronTrigger(minute="*/2"),   # 🔥 Every 2 minutes
    #     id="weekly_summary",
    #     replace_existing=True,
    #     max_instances=1,
    #     misfire_grace_time=3600,
    # )

    # =========================================================
    # MONTHLY SUMMARY
    # Runs First Day of Every Month 03:00 AM (IST)
    # Generates PREVIOUS FULL MONTH
    # =========================================================
    scheduler.add_job(
        func=_run_monthly,
        trigger=CronTrigger(day="1", hour=3, minute=0),
        id="monthly_summary",
        replace_existing=True,
        max_instances=1,
        misfire_grace_time=3600,
    )
    # # =========================================================
    # # MONTHLY SUMMARY (TEST MODE)
    # # Runs Every 2 Minutes
    # # =========================================================
    # scheduler.add_job(
    #     func=_run_monthly,
    #     trigger=CronTrigger(minute="*/2"),   # 🔥 Every 2 minutes
    #     id="monthly_summary",
    #     replace_existing=True,
    #     max_instances=1,
    #     misfire_grace_time=3600,
    # )


    scheduler.start()

    @app.on_event("shutdown")
    def _shutdown():
        logger.info("🔔 Scheduler Stopped")
        scheduler.shutdown()


# =========================================================
# DAILY RUNNER (UNCHANGED)
# =========================================================
def _run_daily():
    logger.info("🚀 Running DAILY Summary Job...")
    try:
        run_daily_summary()
        logger.info("✅ Daily summaries generated successfully.")
    except Exception as e:
        logger.exception("❌ Daily summary failed: %s", e)


# =========================================================
# WEEKLY RUNNER (CORRECT ISO WEEK: PREVIOUS Mon–Sun)
# =========================================================
# =========================================================
# WEEKLY RUNNER (PREVIOUS WEEK: MONDAY → SATURDAY)
# =========================================================
def _run_weekly():
    logger.info("🚀 Running WEEKLY Summary Job...")

    try:
        now = datetime.now(IST)

        # Go to previous week
        last_week = now - timedelta(weeks=1)

        # 🔥 MONDAY of previous week
        week_start = last_week - timedelta(days=last_week.weekday())
        week_start = week_start.replace(hour=0, minute=0, second=0, microsecond=0)

        # 🔥 SATURDAY of previous week (Mon → Sat)
        week_end = week_start + timedelta(days=5)
        week_end = week_end.replace(hour=23, minute=59, second=59, microsecond=999999)

        logger.info("📅 Weekly range (Mon–Sat): %s → %s", week_start, week_end)

        res = run_pipeline_for_period(
            week_start,
            week_end,
            "weekly",
        )

        logger.info("✅ Weekly ML report generated: %s", res.get("report_ids"))

    except Exception as e:
        logger.exception("❌ Weekly pipeline failed: %s", e)

# =========================================================
# MONTHLY RUNNER (CORRECT PREVIOUS FULL MONTH)
# =========================================================
def _run_monthly():
    logger.info("🚀 Running MONTHLY Summary Job...")

    try:
        now = datetime.now(IST)

        # First day of current month
        first_day_current_month = now.replace(
            day=1, hour=0, minute=0, second=0, microsecond=0
        )

        # Last day of previous month
        last_month_end = first_day_current_month - timedelta(microseconds=1)

        # First day of previous month
        last_month_start = last_month_end.replace(
            day=1, hour=0, minute=0, second=0, microsecond=0
        )

        logger.info(
            "📅 Monthly range: %s → %s",
            last_month_start,
            last_month_end,
        )

        res = run_pipeline_for_period(
            last_month_start,
            last_month_end,
            "monthly",
        )

        logger.info(
            "✅ Monthly ML report generated: %s",
            res.get("report_id"),
        )

    except Exception as e:
        logger.exception("❌ Monthly pipeline failed: %s", e)
