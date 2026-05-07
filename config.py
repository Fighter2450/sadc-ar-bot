import os
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

# AllegianceMD login
ALLEGIANCE_URL      = os.getenv("ALLEGIANCE_URL", "https://veracity9.AllegianceMD.com")
ALLEGIANCE_ACCOUNT  = os.getenv("ALLEGIANCE_ACCOUNT", "")
ALLEGIANCE_USERNAME = os.getenv("ALLEGIANCE_USERNAME", "")
ALLEGIANCE_PASSWORD = os.getenv("ALLEGIANCE_PASSWORD", "")

# Billing codes to pull
CHARGE_CODES = [c.strip() for c in os.getenv("CHARGE_CODES", "E0486,K1027").split(",")]

# Email config
EMAIL_SENDER    = os.getenv("EMAIL_SENDER", "")
EMAIL_PASSWORD  = os.getenv("EMAIL_PASSWORD", "")
SMTP_HOST       = os.getenv("EMAIL_SMTP_HOST", "smtp.gmail.com")
SMTP_PORT       = int(os.getenv("EMAIL_SMTP_PORT", "587"))

# ntfy.sh push notifications
NTFY_TOPIC = os.getenv("NTFY_TOPIC", "sadc-ar-reports")
NTFY_URL   = os.getenv("NTFY_URL", "https://ntfy.sh")

# Practice info printed on invoices
PRACTICE_NAME    = "Sleep Apnea Dental Center"
PRACTICE_ADDRESS = "Pittsburgh, PA"
PRACTICE_PHONE   = ""
PRACTICE_EMAIL   = ""
