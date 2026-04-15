"""
Alert notifications — email via Gmail SMTP.

Set these env vars (GitHub Secrets or .env file):
  ALERT_EMAIL     — your Gmail address (sender)
  ALERT_PASSWORD  — Gmail App Password (not your normal password)
  ALERT_TO        — recipient email address (can be same as ALERT_EMAIL,
                    or your phone's SMS gateway e.g. 5551234567@vtext.com for Verizon)

To get a Gmail App Password:
  1. Enable 2-Step Verification on your Google account
  2. Go to myaccount.google.com/apppasswords
  3. Create an app password — copy the 16-character code
  4. Use that as ALERT_PASSWORD
"""
import os
import smtplib
from email.mime.text import MIMEText
import logging

log = logging.getLogger(__name__)


def send_alert(subject: str, body: str) -> None:
    """Send an email/SMS alert. Silently skips if env vars not configured."""
    sender    = os.getenv("ALERT_EMAIL", "").strip()
    password  = os.getenv("ALERT_PASSWORD", "").strip()
    recipient = os.getenv("ALERT_TO", sender).strip()

    if not sender or not password:
        return  # Alerts not configured — skip silently

    try:
        msg = MIMEText(body)
        msg["Subject"] = f"Trading Bot: {subject}"
        msg["From"]    = sender
        msg["To"]      = recipient

        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=10) as smtp:
            smtp.login(sender, password)
            smtp.send_message(msg)
        log.info("Alert sent: %s", subject)
    except Exception as e:
        log.warning("Alert failed (non-critical): %s", e)
