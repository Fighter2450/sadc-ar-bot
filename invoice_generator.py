"""
Invoice / Bill Generator
Creates printable PDF invoices for patients with outstanding balances.
"""

import os
from datetime import date
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, HRFlowable
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_RIGHT, TA_LEFT

import config


def generate_invoice(patient: dict, output_dir: str = None) -> str:
    """
    Generate a PDF invoice for a single patient.

    patient dict keys:
      patient_name, patient_id, patient_dob, doctor,
      charge_code, amount, date_of_service, patient_email (optional)

    Returns path to the generated PDF.
    """
    if output_dir is None:
        output_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "invoices")
    os.makedirs(output_dir, exist_ok=True)

    safe_name = (patient.get("patient_name", "Unknown") or "Unknown").replace(" ", "_").replace("/", "-")
    filename   = f"invoice_{safe_name}_{date.today().isoformat()}.pdf"
    filepath   = os.path.join(output_dir, filename)

    doc    = SimpleDocTemplate(filepath, pagesize=letter,
                               rightMargin=0.75*inch, leftMargin=0.75*inch,
                               topMargin=0.75*inch, bottomMargin=0.75*inch)
    styles = getSampleStyleSheet()
    story  = []

    # ── Header ──────────────────────────────────────────────────────────────
    header_style = ParagraphStyle("Header", parent=styles["Normal"],
                                  fontSize=18, fontName="Helvetica-Bold",
                                  alignment=TA_CENTER, textColor=colors.HexColor("#1a3c6e"))
    sub_style    = ParagraphStyle("Sub", parent=styles["Normal"],
                                  fontSize=10, alignment=TA_CENTER,
                                  textColor=colors.HexColor("#555555"))
    label_style  = ParagraphStyle("Label", parent=styles["Normal"],
                                  fontSize=9, fontName="Helvetica-Bold")
    value_style  = ParagraphStyle("Value", parent=styles["Normal"], fontSize=9)
    title_style  = ParagraphStyle("Title", parent=styles["Normal"],
                                  fontSize=13, fontName="Helvetica-Bold",
                                  textColor=colors.HexColor("#1a3c6e"))
    total_style  = ParagraphStyle("Total", parent=styles["Normal"],
                                  fontSize=12, fontName="Helvetica-Bold",
                                  alignment=TA_RIGHT)
    note_style   = ParagraphStyle("Note", parent=styles["Normal"],
                                  fontSize=8, textColor=colors.grey)

    story.append(Paragraph(config.PRACTICE_NAME, header_style))
    if config.PRACTICE_ADDRESS:
        story.append(Paragraph(config.PRACTICE_ADDRESS, sub_style))
    if config.PRACTICE_PHONE:
        story.append(Paragraph(f"Phone: {config.PRACTICE_PHONE}", sub_style))
    if config.PRACTICE_EMAIL:
        story.append(Paragraph(f"Email: {config.PRACTICE_EMAIL}", sub_style))
    story.append(Spacer(1, 0.1*inch))
    story.append(HRFlowable(width="100%", thickness=2, color=colors.HexColor("#1a3c6e")))
    story.append(Spacer(1, 0.15*inch))

    # ── Invoice Title + Date ─────────────────────────────────────────────────
    story.append(Paragraph("PATIENT STATEMENT", title_style))
    story.append(Spacer(1, 0.05*inch))
    story.append(Paragraph(f"Statement Date: {date.today().strftime('%B %d, %Y')}", value_style))
    story.append(Spacer(1, 0.2*inch))

    # ── Patient Info ─────────────────────────────────────────────────────────
    patient_name = patient.get("patient_name") or patient.get("patient") or "Unknown"
    patient_id   = patient.get("patient_id", "N/A")
    patient_dob  = patient.get("patient_dob", patient.get("dob", "N/A"))
    doctor       = patient.get("doctor", "N/A")

    info_data = [
        ["Patient Name:",  patient_name,   "Account #:",   patient_id],
        ["Date of Birth:", patient_dob,    "Provider:",    doctor],
    ]
    info_table = Table(info_data, colWidths=[1.2*inch, 2.5*inch, 1.0*inch, 2.3*inch])
    info_table.setStyle(TableStyle([
        ("FONTNAME",  (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME",  (2, 0), (2, -1), "Helvetica-Bold"),
        ("FONTSIZE",  (0, 0), (-1, -1), 9),
        ("VALIGN",    (0, 0), (-1, -1), "TOP"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(info_table)
    story.append(Spacer(1, 0.15*inch))
    story.append(HRFlowable(width="100%", thickness=0.5, color=colors.lightgrey))
    story.append(Spacer(1, 0.15*inch))

    # ── Charges Table ────────────────────────────────────────────────────────
    story.append(Paragraph("Charges", title_style))
    story.append(Spacer(1, 0.1*inch))

    charge_code  = patient.get("charge_code", patient.get("code", ""))
    amount       = patient.get("amount", patient.get("balance", "0.00"))
    dos          = patient.get("date_of_service", patient.get("date", "N/A"))
    description  = _code_description(charge_code)

    charges_header = [["Date of Service", "Procedure Code", "Description", "Amount Due"]]
    charges_rows   = [[dos, charge_code, description, f"${_fmt_amount(amount)}"]]

    charges_data  = charges_header + charges_rows
    col_widths    = [1.4*inch, 1.4*inch, 3.0*inch, 1.2*inch]
    charges_table = Table(charges_data, colWidths=col_widths)
    charges_table.setStyle(TableStyle([
        ("BACKGROUND",    (0, 0), (-1, 0),  colors.HexColor("#1a3c6e")),
        ("TEXTCOLOR",     (0, 0), (-1, 0),  colors.white),
        ("FONTNAME",      (0, 0), (-1, 0),  "Helvetica-Bold"),
        ("FONTSIZE",      (0, 0), (-1, -1), 9),
        ("ALIGN",         (-1, 0), (-1, -1), "RIGHT"),
        ("ROWBACKGROUNDS",(0, 1), (-1, -1), [colors.white, colors.HexColor("#f0f4fa")]),
        ("GRID",          (0, 0), (-1, -1), 0.4, colors.lightgrey),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING",    (0, 0), (-1, -1), 6),
    ]))
    story.append(charges_table)
    story.append(Spacer(1, 0.1*inch))

    # ── Total ────────────────────────────────────────────────────────────────
    story.append(Paragraph(f"<b>Total Amount Due: ${_fmt_amount(amount)}</b>", total_style))
    story.append(Spacer(1, 0.3*inch))
    story.append(HRFlowable(width="100%", thickness=0.5, color=colors.lightgrey))
    story.append(Spacer(1, 0.15*inch))

    # ── Payment Instructions ─────────────────────────────────────────────────
    story.append(Paragraph("Payment Information", title_style))
    story.append(Spacer(1, 0.1*inch))
    story.append(Paragraph(
        "Please remit payment at your earliest convenience. "
        "If you have questions about this statement, please contact our office.",
        value_style
    ))
    story.append(Spacer(1, 0.05*inch))
    if config.PRACTICE_PHONE:
        story.append(Paragraph(f"Phone: {config.PRACTICE_PHONE}", value_style))
    if config.PRACTICE_EMAIL:
        story.append(Paragraph(f"Email: {config.PRACTICE_EMAIL}", value_style))

    story.append(Spacer(1, 0.3*inch))
    story.append(Paragraph(
        "This is an official statement from " + config.PRACTICE_NAME + ". "
        "Please keep this for your records.",
        note_style
    ))

    doc.build(story)
    print(f"[+] Invoice generated: {filepath}")
    return filepath


def generate_all_invoices(records: list[dict]) -> list[str]:
    """Generate invoices for all records. Returns list of PDF paths."""
    paths = []
    for record in records:
        try:
            path = generate_invoice(record)
            paths.append(path)
        except Exception as e:
            print(f"[!] Failed to generate invoice for {record}: {e}")
    print(f"[+] Generated {len(paths)} invoices in ar_bot/invoices/")
    return paths


def _code_description(code: str) -> str:
    descriptions = {
        "E0486": "Oral Device/Appliance – Mandibular Advancement Device (Sleep Apnea)",
        "K1027": "Removable Oral Appliance – Dental Sleep Medicine Device",
    }
    return descriptions.get(code.upper(), f"Procedure {code}")


def _fmt_amount(amount) -> str:
    """Normalize amount string to ##.## format."""
    try:
        val = float(str(amount).replace("$", "").replace(",", "").strip())
        return f"{val:,.2f}"
    except (ValueError, TypeError):
        return str(amount)
