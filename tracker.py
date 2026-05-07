"""
Patient/Doctor Tracker
Organizes charge validation data by doctor and patient.
Saves/loads a persistent JSON ledger.
"""

import json
import os
from datetime import date
from collections import defaultdict

LEDGER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ledger.json")


def build_tracker(all_data: dict) -> dict:
    """
    Build a tracker dict from raw scraped data.

    Structure:
    {
      "Doctor Name": {
        "Patient Name": [
          { charge_code, amount, date, status, ... }
        ]
      }
    }
    """
    tracker = defaultdict(lambda: defaultdict(list))

    for code, records in all_data.items():
        for rec in records:
            doctor  = _normalize(rec.get("doctor") or rec.get("provider") or "Unknown Provider")
            patient = _normalize(rec.get("patient_name") or rec.get("patient") or "Unknown Patient")
            entry   = {k: v for k, v in rec.items()}
            entry["charge_code"] = code
            tracker[doctor][patient].append(entry)

    # Convert defaultdict to regular dict for JSON serialization
    return {doc: dict(patients) for doc, patients in tracker.items()}


def save_ledger(tracker: dict):
    """Persist the tracker to disk."""
    os.makedirs(os.path.dirname(LEDGER_PATH), exist_ok=True)
    payload = {
        "last_updated": date.today().isoformat(),
        "data": tracker
    }
    with open(LEDGER_PATH, "w") as f:
        json.dump(payload, f, indent=2)
    print(f"[+] Ledger saved to {LEDGER_PATH}")


def load_ledger() -> dict:
    """Load the persisted ledger."""
    if not os.path.exists(LEDGER_PATH):
        return {}
    with open(LEDGER_PATH) as f:
        payload = json.load(f)
    return payload.get("data", {})


def print_summary(tracker: dict):
    """Print a human-readable summary to the console."""
    print("\n" + "="*60)
    print("  ACCOUNTS RECEIVABLE SUMMARY — Sleep Apnea Dental Center")
    print(f"  Date: {date.today().strftime('%B %d, %Y')}")
    print("="*60)

    if not tracker:
        print("  No data found.")
        return

    grand_total = 0.0

    for doctor, patients in tracker.items():
        print(f"\n  Provider: {doctor}")
        print("  " + "-"*50)
        doc_total = 0.0

        for patient, charges in patients.items():
            for charge in charges:
                amt   = _parse_amount(charge.get("amount", charge.get("balance", "0")))
                code  = charge.get("charge_code", charge.get("code", ""))
                dos   = charge.get("date_of_service", charge.get("date", ""))
                status = charge.get("status", "")
                print(f"    Patient : {patient}")
                print(f"    Code    : {code}   Date: {dos}   Amount: ${amt:.2f}   Status: {status}")
                print()
                doc_total   += amt
                grand_total += amt

        print(f"  Provider Total: ${doc_total:,.2f}")

    print("\n" + "="*60)
    print(f"  GRAND TOTAL DUE: ${grand_total:,.2f}")
    print("="*60 + "\n")


def _normalize(s: str) -> str:
    return (s or "Unknown").strip().title()


def _parse_amount(value) -> float:
    try:
        return float(str(value).replace("$", "").replace(",", "").strip())
    except (ValueError, TypeError):
        return 0.0
