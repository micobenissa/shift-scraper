"""Configuration — loads from environment variables."""
import os
from dotenv import load_dotenv

load_dotenv()

# OWFG Portal
TM_PORTAL_LOGIN_URL = "https://tmportal.owfg.com/index.php?id=login"

# TM Portal credentials
TM_ID = os.getenv("TM_ID")
TM_PASSWORD = os.getenv("TM_PASSWORD")
STORE_ID = os.getenv("STORE_ID", "")

# Pay
HOURLY_WAGE = float(os.getenv("HOURLY_WAGE", "15.00"))
SUNDAY_PREMIUM = float(os.getenv("SUNDAY_PREMIUM", "1.00"))

# Browser
HEADLESS_MODE = os.getenv("HEADLESS_MODE", "true").lower() == "true"
PAGE_LOAD_TIMEOUT = 30  # seconds

# App auth (single user)
APP_PASSWORD = os.getenv("APP_PASSWORD")

# DB
DATABASE_URL = os.getenv("DATABASE_URL")

# Render injects $PORT; default for local dev.
PORT = int(os.getenv("PORT", "10000"))
