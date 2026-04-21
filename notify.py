"""
Alert notifications via ntfy.sh — free push notifications to your phone.

No setup required. Notifications go to the ntfy app on your iPhone.
Topic: roccotrades
"""
import logging
import requests

log = logging.getLogger(__name__)

NTFY_TOPIC = "roccotrades"
NTFY_URL   = f"https://ntfy.sh/{NTFY_TOPIC}"


def send_alert(subject: str, body: str) -> None:
    """Send a push notification to the ntfy app. Silently skips on failure."""
    try:
        requests.post(
            NTFY_URL,
            data=body.encode("utf-8"),
            headers={"Title": subject},
            timeout=10,
        )
        log.info("Alert sent: %s", subject)
    except Exception as e:
        log.warning("Alert failed (non-critical): %s", e)
