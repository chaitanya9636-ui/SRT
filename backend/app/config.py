# # app/config.py
# import os
# from dotenv import load_dotenv

# load_dotenv()

# # ----------------------------------------
# # 🔵 MYSQL CONFIG
# # ----------------------------------------
# MYSQL_HOST = os.getenv("DB_HOST")
# MYSQL_USER = os.getenv("DB_USER")
# MYSQL_PASSWORD = os.getenv("DB_PASS")
# MYSQL_NAME = os.getenv("DB_NAME")

# MYSQL_POOL_NAME = "myreflection_pool"
# MYSQL_POOL_SIZE = 5

# # ----------------------------------------
# # 🟢 MONGO CONFIG
# # ----------------------------------------
# # FIX: .env uses MONGO_URI — aligned key name here
# MONGO_URL = os.getenv("MONGO_URI")
# MONGO_DB_NAME = os.getenv("MONGO_DB_NAME")

# # ----------------------------------------
# # 🟣 JWT CONFIG
# # ----------------------------------------
# JWT_SECRET = os.getenv("JWT_SECRET", "SUPER_SECRET_KEY_CHANGE_THIS")
# JWT_ALGO = "HS256"
# JWT_EXPIRE_MINUTES = 60 * 24   # 1 day

# # ----------------------------------------
# # 🔥 GROQ AI CONFIG
# # ----------------------------------------
# GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
# GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.1-8b-instant")  # FIX: default matched to .env value

# # Kept for backward compatibility — both point to Groq model
# AI_MODEL = GROQ_MODEL
# DOC_AI_MODEL = GROQ_MODEL
# DOC_AI_TIMEOUT = int(os.getenv("DOC_AI_TIMEOUT", "180"))

# # ----------------------------------------
# # ✉ EMAIL CONFIG
# # ----------------------------------------
# EMAIL_SENDER = os.getenv("EMAIL_SENDER")
# EMAIL_PASSWORD = os.getenv("EMAIL_PASSWORD")
# EMAIL_SMTP = "smtp.gmail.com"
# EMAIL_PORT = 587



# app/config.py
import os
from pathlib import Path
from dotenv import load_dotenv

# Resolve .env relative to this file's location so it works
# regardless of which directory uvicorn is launched from.
_env_path = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(dotenv_path=_env_path)

# ----------------------------------------
# 🔵 MYSQL CONFIG
# ----------------------------------------
MYSQL_HOST = os.getenv("DB_HOST")
MYSQL_USER = os.getenv("DB_USER")
MYSQL_PASSWORD = os.getenv("DB_PASS")
MYSQL_NAME = os.getenv("DB_NAME")

MYSQL_POOL_NAME = "myreflection_pool"
MYSQL_POOL_SIZE = 5

# ----------------------------------------
# 🟢 MONGO CONFIG
# ----------------------------------------
# FIX: .env uses MONGO_URI — aligned key name here
MONGO_URL = os.getenv("MONGO_URI")
MONGO_DB_NAME = os.getenv("MONGO_DB_NAME")

# ----------------------------------------
# 🟣 JWT CONFIG
# ----------------------------------------
JWT_SECRET = os.getenv("JWT_SECRET", "SUPER_SECRET_KEY_CHANGE_THIS")
JWT_ALGO = "HS256"
JWT_EXPIRE_MINUTES = 60 * 24   # 1 day

# ----------------------------------------
# 🔥 GROQ AI CONFIG
# ----------------------------------------
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.1-8b-instant")  # FIX: default matched to .env value

# Kept for backward compatibility — both point to Groq model
AI_MODEL = GROQ_MODEL
DOC_AI_MODEL = GROQ_MODEL
DOC_AI_TIMEOUT = int(os.getenv("DOC_AI_TIMEOUT", "180"))

# ----------------------------------------
# ✉ EMAIL CONFIG
# ----------------------------------------
EMAIL_SENDER = os.getenv("EMAIL_SENDER")
EMAIL_PASSWORD = os.getenv("EMAIL_PASSWORD")
EMAIL_SMTP = "smtp.gmail.com"
EMAIL_PORT = 587