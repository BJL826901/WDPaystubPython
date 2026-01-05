import os
import re
import pdfplumber
import fitz  # PyMuPDF
import csv
from datetime import datetime, timedelta
import time
import argparse
from zipfile import ZipFile

# ------------------------------
# ROBUST PAY GROUP EXTRACTION
# ------------------------------

def extract_employee_info_and_paygroup(text):
    fields = {
        "Employee ID": "Not found",
        "Period Starting": "Not found",
        "Period Ending": "Not found",
        "Pay Date": "Not found",
        "Check Sort Group": "",
        "Pay Group": "Not found"
    }

    lines = text.splitlines()
    date_pattern = re.compile(r"\d{2}-\d{2}-\d{4}")

    for line in lines:
        dates = date_pattern.findall(line)
        if len(dates) == 3:
            emp_id_match = re.match(r"\b(\d{6})\b", line)
            if emp_id_match:
                fields["Employee ID"] = emp_id_match.group(1)

            fields["Period Starting"] = dates[0]
            fields["Period Ending"] = dates[1]
            fields["Pay Date"] = dates[2]

            after_last_date = line.split(dates[2], 1)[1].strip()

            m = re.match(r"^(\d+)\s+(.*)$", after_last_date)
            if m:
                fields["Check Sort Group"] = m.group(1)
                fields["Pay Group"] = m.group(2).strip()
            else:
                fields["Pay Group"] = after_last_date.strip() or "Not found"

            return fields

    return fields

# ------------------------------
# EXISTING FIELD EXTRACTION
# ------------------------------

def extract_gross_pay(text):
    for line in text.splitlines():
        if "Gross Pay" in line:
            numbers = re.findall(r"\d[\d,]*\.\d{2}", line)
            if len(numbers) >= 3:
                return numbers[2]
    return "Not found"


def extract_net_pay(text):
    patterns = [
        re.compile(r"Pay\s*[:]\s*\$?([\d,]+\.\d{2})", re.IGNORECASE),
        re.compile(r"Total Direct Deposits\s+([\d,]+\.\d{2})", re.IGNORECASE),
        re.compile(r"Net Pay.*?([\d,]+\.\d{2})", re.IGNORECASE | re.DOTALL),
    ]

    for p in patterns:
        m = p.search(text)
        if m:
            return m.group(1).replace(",", "")

    return "Not found"


def extract_eft_check_no(text):
    m = re.search(r"(?:EFT No|Check No)[:\s]*([\d]+)", text, re.IGNORECASE)
    return m.group(1) if m else "Not found"


def extract_fields_from_page(text):
    fields = extract_employee_info_and_paygroup(text)
    fields["Gross Pay"] = extract_gross_pay(text).replace(",", "")
    fields["Net Pay"] = extract_net_pay(text)
    fields["EFT / Check No"] = extract_eft_check_no(text)
    return fields

# ------------------------------
# DATE FORMATTER
# ------------------------------

def format_date_with_timezone(date_str):
    try:
        dt = datetime.strptime(date_str, "%m-%d-%Y")

        if time.localtime().tm_isdst and time.daylight:
            offset_sec = -time.altzone
        else:
            offset_sec = -time.timezone

        offset = timedelta(seconds=offset_sec)
        hours = int(offset.total_seconds() // 3600)
        minutes = int((abs(offset.total_seconds()) % 3600) // 60)
        sign = "+" if hours >= 0 else "-"

        tz_str = f"{sign}{abs(hours):02d}:{minutes:02d}"
        return dt.strftime("%Y-%m-%d") + tz_str
    except Exception:
        return "Invalid Date"

# ------------------------------
# SAVE SINGLE PAGE PDF
# ------------------------------

def save_single_page_pdf(doc, page_num, emp_id, output_dir):
    new_pdf = fitz.open()
    new_pdf.insert_pdf(doc, from_page=page_num, to_page=page_num)
    pdf_path = os.path.join(output_dir, f"{emp_id}.pdf")
    new_pdf.save(pdf_path)
    new_pdf.close()
    return pdf_path

# ------------------------------
# SAVE SINGLE PAGE TXT
# ------------------------------

def save_single_page_txt(text, emp_id, output_dir):
    txt_path = os.path.join(output_dir, f"{emp_id}.txt")
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(text)
    return txt_path

# ------------------------------
# ZIP CREATION AND CLEANUP
# ------------------------------

def create_zip_of_generated_pdfs(output_dir):
    today = datetime.now().strftime("%Y%m%d")
    zip_filename = f"Walbec_Payslips_{today}.zip"
    zip_path = os.path.join(output_dir, zip_filename)

    files_to_zip = [
        f for f in os.listdir(output_dir)
        if re.fullmatch(r"\d+\.(pdf|txt)", f)
    ]

    with ZipFile(zip_path, "w") as zipf:
        for fname in files_to_zip:
            zipf.write(os.path.join(output_dir, fname), arcname=fname)

    for fname in files_to_zip:
        try:
            os.remove(os.path.join(output_dir, fname))
        except Exception:
            pass

    return zip_path

# ------------------------------
# PROCESS PDF
# ------------------------------

def process_pdf(pdf_path, output_dir):
    today = datetime.now().strftime("%Y%m%d")
    manifest_filename = f"Walbec_Manifest_{today}.csv"
    manifest_path = os.path.join(output_dir, manifest_filename)

    with open(manifest_path, "w", newline="", encoding="utf-8") as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow([
            "Worker", "Pay_Group", "Pay_Period_End_Date", "Payment_Date",
            "Net_Amount", "Gross_Amount", "Currency", "Check_Number",
            "Display_Date", "File_Name"
        ])

        with pdfplumber.open(pdf_path) as pdf:
            doc = fitz.open(pdf_path)

            for page_num, page in enumerate(pdf.pages):
                text = page.extract_text() or ""
                fields = extract_fields_from_page(text)

                emp_id = fields.get("Employee ID") or f"page_{page_num + 1}"

                save_single_page_pdf(doc, page_num, emp_id, output_dir)
                save_single_page_txt(text, emp_id, output_dir)

                writer.writerow([
                    emp_id,
                    fields.get("Pay Group"),
                    format_date_with_timezone(fields.get("Period Ending")),
                    format_date_with_timezone(fields.get("Pay Date")),
                    fields.get("Net Pay"),
                    fields.get("Gross Pay"),
                    "USD",
                    fields.get("EFT / Check No"),
                    format_date_with_timezone(fields.get("Pay Date")),
                    f"{emp_id}.pdf"
                ])

                print(f"Processed page {page_num + 1}: {emp_id}")

    zip_path = create_zip_of_generated_pdfs(output_dir)
    print(f"\nCreated ZIP: {zip_path}")
    print(f"Manifest saved: {manifest_path}")

# ------------------------------
# MAIN
# ------------------------------

def main():
    parser = argparse.ArgumentParser(description="Split PDF, extract data, produce manifest and ZIP")
    parser.add_argument("pdf_path", help="Path to PDF file")
    args = parser.parse_args()

    output_dir = os.path.dirname(args.pdf_path)
    process_pdf(args.pdf_path, output_dir)


if __name__ == "__main__":
    main()
