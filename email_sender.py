"""
Email Sender
Sends patient invoices via email (SMTP).
Gmail users: use an App Password (not your main password).
"""

import smtplib
import os
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders

import config


def send_invoice_email(patient: dict, pdf_path: str) -> bool:
    """
    Email a PDF invoice to a patient.

    patient dict should include 'patient_email' and 'patient_name'.
    Returns True on success.
    """
    if not config.EMAIL_SENDER or not config.EMAIL_PASSWORD:
        print("[!] Email not configured. Set EMAIL_SENDER and EMAIL_PASSWORD in .env")
        return False

    recipient = patient.get("patient_email", "").strip()
    if not recipient:
        print(f"[!] No email address for patient: {patient.get('patient_name', 'Unknown')}")
        return False

    patient_name = patient.get("patient_name", "Valued Patient")
    amount       = patient.get("amount", "")

    # ── Build message ───────────────────────────────────────────────────────
    msg = MIMEMultipart()
    msg["From"]    = config.EMAIL_SENDER
    msg["To"]      = recipient
    msg["Subject"] = f"Your Statement from {config.PRACTICE_NAME}"

    body = f"""Dear {patient_name},

Please find attached your statement from {config.PRACTICE_NAME}.

{"Amount Due: $" + str(amount) if amount else ""}

If you have any questions about this statement, please don't hesitate to contact our office.

Thank you for choosing {config.PRACTICE_NAME}.

Sincerely,
{config.PRACTICE_NAME}
{config.PRACTICE_ADDRESS}
{config.PRACTICE_PHONE}
"""
    msg.attach(MIMEText(body, "plain"))

    # ── Attach PDF ──────────────────────────────────────────────────────────
    if pdf_path and os.path.exists(pdf_path):
        with open(pdf_path, "rb") as f:
            part = MIMEBase("application", "octet-stream")
            part.set_payload(f.read())
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", f"attachment; filename={os.path.basename(pdf_path)}")
        msg.attach(part)

    # ── Send ────────────────────────────────────────────────────────────────
    try:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT) as server:
            server.starttls()
            server.login(config.EMAIL_SENDER, config.EMAIL_PASSWORD)
            server.sendmail(config.EMAIL_SENDER, recipient, msg.as_string())
        print(f"[+] Email sent to {recipient} ({patient_name})")
        return True
    except Exception as e:
        print(f"[!] Failed to send email to {recipient}: {e}")
        return False


def send_all_invoices(records: list[dict], pdf_paths: list[str]) -> dict:
    """
    Send emails for all records that have a patient_email.
    Returns summary dict {sent: int, failed: int, skipped: int}
    """
    summary = {"sent": 0, "failed": 0, "skipped": 0}
    for i, record in enumerate(records):
        pdf = pdf_paths[i] if i < len(pdf_paths) else None
        email = record.get("patient_email", "").strip()

        if not email:
            summary["skipped"] += 1
            continue

        ok = send_invoice_email(record, pdf)
        if ok:
            summary["sent"] += 1
        else:
            summary["failed"] += 1

    print(f"\n[+] Email summary: {summary}")
    return summary
