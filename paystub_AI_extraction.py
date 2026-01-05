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
    """
    Return a dict with keys:
      Employee ID, Period Starting, Period Ending, Pay Date,
      Check Sort Group, Pay Group
    If no match found, values are 'Not found'.
    """
    fields = {
        "Employee ID": "Not found",
        "Period Starting": "Not found",
        "Period Ending": "Not found",
        "Pay Date": "Not found",
        "Check Sort Group": "",
        "Pay Group": "Not found"
    }

    # Split text into lines for stability
    lines = text.splitlines()
    date_pattern = re.compile(r"\d{2}-\d{2}-\d{4}")

    for line in lines:
        # Find all dates in this line
        dates = date_pattern.findall(line)
        if len(dates) == 3:
            # Employee line found
            emp_id_match = re.match(r"\b(\d{6})\b", line)
            if emp_id_match:
                fields["Employee ID"] = emp_id_match.group(1)
            fields["Period Starting"] = dates[0]
            fields["Period Ending"] = dates[1]
            fields["Pay Date"] = dates[2]

            # Everything after last date
            after_last_date = line.split(dates[2], 1)[1].strip()

            # Optional check sort group
            m = re.match(r"^(\d+)\s+(.*)$", after_last_date)
            if m:
                fields["Check Sort Group"] = m.group(1)
                fields["Pay Group"] = m.group(2).strip()
            else:
                fields["Pay Group"] = after_last_date.strip() or "Not found"

            return fields

    return fields  # no matching line found

# ------------------------------
# EXISTING FIELD EXTRACTION (unchanged)
# ------------------------------

def extract_gross_pay(text):
    lines = text.splitlines()
    for line in lines:
        if "Gross Pay" in line:
            numbers = re.findall(r"\d[\d,]*\.\d{2}", line)
            if len(numbers) >= 3:
                return numbers[2]
    return "Not found"


def extract_net_pay(text):
    pattern1 = re.compile(r"Pay\s*[:]\s*\$?([\d,]+\.\d{2})", re.IGNORECASE)
    m1 = pattern1.search(text)
    if m1:
        return m1.group(1).replace(",", "")

    pattern2 = re.compile(r"Total Direct Deposits\s+([\d,]+\.\d{2})", re.IGNORECASE)
    m2 = pattern2.search(text)
    if m2:
        return m2.group(1).replace(",", "")

    pattern3 = re.compile(r"Net Pay.*?([\d,]+\.\d{2})", re.IGNORECASE | re.DOTALL)
    m3 = pattern3.search(text)
    if m3:
        return m3.group(1).replace(",", "")

    return "Not found"


def extract_eft_check_no(text):
    pattern = re.compile(r"(?:EFT No|Check No)[:\s]*([\d]+)", re.IGNORECASE)
    m = pattern.search(text)
    return m.group(1) if m else "Not found"


def extract_fields_from_page(text):
    header_fields = extract_employee_info_and_paygroup(text)
    header_fields["Gross Pay"] = extract_gross_pay(text).replace(",", "")
    header_fields["Net Pay"] = extract_net_pay(text)
    header_fields["EFT / Check No"] = extract_eft_check_no(text)
    return header_fields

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
# SAVE SINGLE PAGE
# ------------------------------

def save_single_page_pdf(doc, page_num, emp_id, output_dir):
    new_pdf = fitz.open()
    new_pdf.insert_pdf(doc, from_page=page_num, to_page=page_num)
    pdf_path = os.path.join(output_dir, f"{emp_id}.pdf")
    new_pdf.save(pdf_path)
    new_pdf.close()
    return pdf_path

# ------------------------------
# ZIP CREATION AND CLEANUP
# ------------------------------

def create_zip_of_generated_pdfs(output_dir):
    today = datetime.now().strftime("%Y%m%d")
    zip_filename = f"Walbec_Payslips_{today}.zip"
    zip_path = os.path.join(output_dir, zip_filename)

    pdf_files_to_zip = [f for f in os.listdir(output_dir) if re.fullmatch(r"\d+\.pdf", f)]

    with ZipFile(zip_path, "w") as zipf:
        for fname in pdf_files_to_zip:
            zipf.write(os.path.join(output_dir, fname), arcname=fname)

    # Remove individual PDFs after zipping
    for fname in pdf_files_to_zip:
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

                emp_id = fields.get("Employee ID") or f"page_{page_num+1}"

                save_single_page_pdf(doc, page_num, emp_id, output_dir)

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
