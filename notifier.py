"""
Notifier — sends push notifications via ntfy.sh
and generates a visual HTML report.

ntfy.sh setup:
  1. Download the ntfy app on your phone (iOS or Android)
  2. Subscribe to your topic: sadc-ar-reports
  3. Notifications will arrive automatically when the bot runs

HTML Report:
  Opens a visual table in your browser showing all patients,
  their doctor, CPT code, charges, and balance due.
"""

import os
import requests
import webbrowser
from datetime import date

import config


# ─── Push Notification ──────────────────────────────────────────────────────

def send_ntfy(title: str, message: str, priority: str = "default", tags: list = None):
    """
    Send a push notification via ntfy.sh to your phone.
    priority: min | low | default | high | urgent
    tags: emoji tags e.g. ['dollar', 'clipboard']
    """
    url = f"{config.NTFY_URL}/{config.NTFY_TOPIC}"
    headers = {
        "Title":    title,
        "Priority": priority,
        "Tags":     ",".join(tags or []),
    }
    try:
        resp = requests.post(url, data=message.encode("utf-8"), headers={k: v.encode("ascii", "ignore").decode() for k, v in headers.items()}, timeout=10)
        if resp.status_code == 200:
            print(f"[+] ntfy notification sent: '{title}'")
        else:
            print(f"[!] ntfy returned {resp.status_code}: {resp.text[:100]}")
    except Exception as e:
        print(f"[!] ntfy failed: {e}")


def notify_report_complete(tracker: dict, records: list):
    """Send a summary notification after the AR report runs."""
    if not config.NTFY_TOPIC:
        return

    total_patients = len(set(r.get("patient_name", "") for r in records if r.get("patient_name")))
    total_balance  = sum(_amt(r.get("balance", r.get("total_charge", "0"))) for r in records)

    # Build per-doctor patient counts
    from collections import defaultdict
    doctor_patients = defaultdict(set)
    for r in records:
        doc  = r.get("doctor", "Unknown")
        name = r.get("patient_name", "")
        if doc and name:
            doctor_patients[doc].add(name)

    doctor_lines = "\n".join(
        f"  Dr. {doc}: {len(pts)} patient{'s' if len(pts) != 1 else ''}"
        for doc, pts in sorted(doctor_patients.items())
    )

    msg = (
        f"Codes: E0486, K1027\n"
        f"Total patients: {total_patients}\n"
        f"Total balance: ${total_balance:,.2f}\n"
        f"\nBy doctor:\n{doctor_lines}\n"
        f"\nRun date: {date.today().strftime('%m/%d/%Y')}"
    )
    send_ntfy(
        title=f"SADC AR Report Ready - {total_patients} patients",
        message=msg,
        priority="high",
        tags=["dollar", "clipboard", "medical_symbol"],
    )


def notify_invoices_sent(count: int):
    """Notify how many invoices were emailed."""
    send_ntfy(
        title=f"SADC: {count} invoice(s) sent",
        message=f"{count} patient invoice(s) emailed on {date.today().strftime('%m/%d/%Y')}.",
        priority="default",
        tags=["envelope"],
    )


# ─── Visual HTML Report ──────────────────────────────────────────────────────

def generate_html_report(records: list, open_browser: bool = True) -> str:
    """
    Generate a visual HTML report grouped by doctor.
    Shows patient name, DOB, insurance, CPT code, total charge, paid, balance.
    Returns the path to the HTML file.
    """
    from collections import defaultdict

    output_dir = os.path.dirname(os.path.abspath(__file__))
    html_path  = os.path.join(output_dir, f"ar_report_{date.today().isoformat()}.html")

    # Group by doctor
    by_doctor = defaultdict(list)
    for r in records:
        doc = (r.get("doctor") or "Unknown Provider").strip()
        by_doctor[doc].append(r)

    grand_total   = sum(_amt(r.get("balance", r.get("total_charge", "0"))) for r in records)
    total_patients = len(set(r.get("patient_name", "") for r in records if r.get("patient_name")))

    rows_html = ""
    for doctor, pts in sorted(by_doctor.items()):
        doc_total = sum(_amt(r.get("balance", r.get("total_charge", "0"))) for r in pts)
        rows_html += f"""
        <tr class="doctor-header">
          <td colspan="9">
            <strong>Provider: {_esc(doctor)}</strong>
            &nbsp;&nbsp; ({len(pts)} patient{'s' if len(pts)!=1 else ''})
            &nbsp;&nbsp; Subtotal: <strong>${doc_total:,.2f}</strong>
          </td>
        </tr>"""
        for r in pts:
            balance = _amt(r.get("balance", r.get("total_charge", "0")))
            paid    = _amt(r.get("paid", "0"))
            total   = _amt(r.get("total_charge", "0"))
            cpt     = r.get("cpt_code") or r.get("charge_code") or ""
            rows_html += f"""
        <tr>
          <td>{_esc(r.get('patient_name',''))}</td>
          <td>{_esc(r.get('patient_account',''))}</td>
          <td>{_esc(r.get('dob',''))}</td>
          <td>{_esc(r.get('insurance_name',''))}</td>
          <td>{_esc(cpt)}</td>
          <td class="money">${total:,.2f}</td>
          <td class="money paid">${paid:,.2f}</td>
          <td class="money balance">${balance:,.2f}</td>
          <td>{_esc(r.get('date_of_service',''))}</td>
        </tr>"""

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>SADC Accounts Receivable Report — {date.today().strftime('%m/%d/%Y')}</title>
<style>
  body      {{ font-family: Arial, sans-serif; font-size: 13px; margin: 20px; background: #f5f7fa; color: #222; }}
  h1        {{ color: #1a3c6e; border-bottom: 3px solid #1a3c6e; padding-bottom: 8px; }}
  .summary  {{ display: flex; gap: 24px; margin: 16px 0 24px; }}
  .card     {{ background: white; border-radius: 8px; padding: 16px 24px;
               box-shadow: 0 2px 6px rgba(0,0,0,0.08); min-width: 140px; }}
  .card h3  {{ margin: 0 0 6px; font-size: 12px; color: #888; text-transform: uppercase; }}
  .card p   {{ margin: 0; font-size: 22px; font-weight: bold; color: #1a3c6e; }}
  table     {{ width: 100%; border-collapse: collapse; background: white;
               box-shadow: 0 2px 6px rgba(0,0,0,0.08); border-radius: 8px; overflow: hidden; }}
  th        {{ background: #1a3c6e; color: white; padding: 10px 12px; text-align: left; font-size: 12px; }}
  td        {{ padding: 8px 12px; border-bottom: 1px solid #e8ecf0; }}
  tr:hover td  {{ background: #f0f4fa; }}
  .doctor-header td {{ background: #e8ecf0; font-size: 13px; padding: 10px 12px; }}
  .money    {{ text-align: right; font-family: monospace; }}
  .balance  {{ font-weight: bold; color: #c0392b; }}
  .paid     {{ color: #27ae60; }}
  .footer   {{ margin-top: 24px; color: #888; font-size: 11px; text-align: center; }}
  @media print {{
    body {{ background: white; }}
    .card {{ box-shadow: none; border: 1px solid #ccc; }}
    table {{ box-shadow: none; }}
  }}
</style>
</head>
<body>
<h1>Sleep Apnea Dental Center — Accounts Receivable</h1>
<p>Charge Validation Report &nbsp;|&nbsp; CPT Codes: <strong>E0486, K1027</strong>
   &nbsp;|&nbsp; Generated: <strong>{date.today().strftime('%B %d, %Y')}</strong></p>

<div class="summary">
  <div class="card"><h3>Total Patients</h3><p>{total_patients}</p></div>
  <div class="card"><h3>Total Balance Due</h3><p>${grand_total:,.2f}</p></div>
  <div class="card"><h3>Providers</h3><p>{len(by_doctor)}</p></div>
  <div class="card"><h3>Codes</h3><p>E0486, K1027</p></div>
</div>

<table>
  <thead>
    <tr>
      <th>Patient Name</th>
      <th>Account #</th>
      <th>DOB</th>
      <th>Insurance</th>
      <th>CPT</th>
      <th>Total Charge</th>
      <th>Paid</th>
      <th>Balance Due</th>
      <th>Date of Service</th>
    </tr>
  </thead>
  <tbody>
    {rows_html}
  </tbody>
</table>

<div class="footer">
  Sleep Apnea Dental Center &nbsp;|&nbsp; Pittsburgh, PA &nbsp;|&nbsp;
  Report generated {date.today().strftime('%m/%d/%Y')} &nbsp;|&nbsp; Confidential
</div>
</body>
</html>"""

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"[+] HTML report saved: {html_path}")

    if open_browser:
        webbrowser.open(f"file:///{html_path.replace(chr(92), '/')}")
        print("[+] Report opened in browser")

    return html_path


def _amt(val) -> float:
    try:
        return float(str(val).replace("$", "").replace(",", "").strip() or "0")
    except (ValueError, TypeError):
        return 0.0


def _esc(s) -> str:
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
