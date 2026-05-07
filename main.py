"""
Sleep Apnea Dental Center — Accounts Receivable Bot
=====================================================
Runs the full pipeline:
  1. Log into AllegianceMD (veracity9)
  2. Pull charge validation reports for E0486,K1027
  3. Track patients by doctor
  4. Generate visual HTML report (opens in browser)
  5. Generate printable PDF invoices
  6. Send push notification to phone via ntfy.sh
  7. (Optional) Email invoices to patients

Usage:
    python main.py                 # full run
    python main.py --print-only    # PDFs only, no email
    python main.py --email-only    # email from existing ledger
    python main.py --summary       # show ledger summary, no scrape
    python main.py --report-only   # just show the visual HTML report
"""

import argparse
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

from allegiance_scraper  import run_charge_validation_reports
from invoice_generator   import generate_all_invoices
from email_sender        import send_all_invoices
from tracker             import build_tracker, save_ledger, load_ledger, print_summary
from notifier            import generate_html_report, notify_report_complete, notify_invoices_sent


def flatten(tracker: dict) -> list[dict]:
    """Flatten tracker dict into a list of record dicts."""
    records = []
    for doctor, patients in tracker.items():
        for patient_name, charges in patients.items():
            for charge in charges:
                rec = dict(charge)
                rec["doctor"]       = doctor
                rec["patient_name"] = patient_name
                records.append(rec)
    return records


def main():
    parser = argparse.ArgumentParser(description="SADC Accounts Receivable Bot")
    parser.add_argument("--print-only",  action="store_true", help="PDFs only, no email")
    parser.add_argument("--email-only",  action="store_true", help="Email from existing ledger")
    parser.add_argument("--summary",     action="store_true", help="Show ledger summary")
    parser.add_argument("--report-only", action="store_true", help="Open HTML report from ledger")
    args = parser.parse_args()

    # ── Summary only ──────────────────────────────────────────────────────────
    if args.summary:
        tracker = load_ledger()
        if not tracker:
            print("[!] No ledger found. Run a full scrape first.")
        else:
            print_summary(tracker)
            records = flatten(tracker)
            generate_html_report(records)
        return

    # ── HTML report from existing ledger ──────────────────────────────────────
    if args.report_only:
        tracker = load_ledger()
        if not tracker:
            print("[!] No ledger found.")
            return
        records = flatten(tracker)
        generate_html_report(records)
        return

    # ── Email from existing ledger ────────────────────────────────────────────
    if args.email_only:
        tracker = load_ledger()
        if not tracker:
            print("[!] No ledger found. Run a full scrape first.")
            return
        records   = flatten(tracker)
        pdf_paths = generate_all_invoices(records)
        result    = send_all_invoices(records, pdf_paths)
        notify_invoices_sent(result.get("sent", 0))
        return

    # ── Full run ──────────────────────────────────────────────────────────────
    print("\n" + "="*60)
    print("  SADC Accounts Receivable Bot - Starting")
    print("="*60 + "\n")

    # Step 1: Scrape AllegianceMD
    print("[STEP 1] Logging into AllegianceMD and pulling reports...")
    all_data = run_charge_validation_reports()

    if not all_data or not any(all_data.values()):
        print("\n[!] No patient records returned from AllegianceMD.")
        print("    Check screenshots in this folder for clues.")
        return

    # Flatten raw records (all_data may be {'combined': [records]})
    raw_records = []
    for v in all_data.values():
        raw_records.extend(v)

    # Filter to real patient rows (skip junk)
    patient_records = [
        r for r in raw_records
        if r.get("patient_name") and r.get("patient_account")
        and not r["patient_name"].lower().startswith(
            ("patient status", "entity", "class:", "marketing", "posted by",
             "facility:", "assigned", "encounter date", "posting date",
             "balance:", "cpt:", "flag:", "charge type", "birth date",
             "age:", "include note", "signed date", "number of",
             "total visits", "total applied", "total charges", "summary")
        )
    ]
    print(f"[+] Found {len(patient_records)} valid patient records")

    # Step 2: Build tracker
    print("\n[STEP 2] Building patient/doctor tracker...")
    tracker = build_tracker({"combined": patient_records})
    save_ledger(tracker)
    print_summary(tracker)

    # Step 3: Visual HTML report + phone notification
    print("\n[STEP 3] Generating visual report...")
    generate_html_report(patient_records, open_browser=True)
    notify_report_complete(tracker, patient_records)

    # Step 4: PDF invoices
    print("\n[STEP 4] Generating PDF invoices...")
    records   = flatten(tracker)
    pdf_paths = generate_all_invoices(records)

    # Step 5: Email (unless --print-only)
    if not args.print_only:
        patients_with_email = [r for r in records if r.get("patient_email")]
        if patients_with_email:
            print(f"\n[STEP 5] Emailing {len(patients_with_email)} invoices...")
            result = send_all_invoices(records, pdf_paths)
            notify_invoices_sent(result.get("sent", 0))
        else:
            print("\n[STEP 5] No patient emails in data - skipping.")
            print("         Add emails to ledger.json to enable emailing.")
    else:
        print("\n[STEP 5] --print-only flag set, skipping email.")

    print("\n[+] AR Bot complete.")
    print(f"    HTML report:  ar_report_{__import__('datetime').date.today().isoformat()}.html")
    print(f"    PDFs:         invoices/")
    print(f"    Ledger:       ledger.json")
    print(f"    Raw data:     charge_data.csv")


if __name__ == "__main__":
    main()
