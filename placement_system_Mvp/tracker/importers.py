"""
Parses the official T&P Excel template (Sample-data-structure-TNP.xlsx, v2 -
the version with "Name of Company" and "City" as separate columns in the
Internship block) into Student / Placement / Internship records.

TEMPLATE STRUCTURE (single sheet, three stacked blocks, in this exact order):
  1. "Placement-Data-format"   - two-row header ("Job Details" spans 4 sub-columns)
  2. "Roll Call List"          - single-row header
  3. "Internship data format"  - single-row header

This parser is written against that *fixed* official layout - it looks for
the block marker text, not just fixed row numbers, so faculty can add/remove
data rows freely, but it will break if the block marker text itself, or the
column headers, are renamed. See PLACEMENT_HEADER_MAP / ROLL_CALL_HEADER_MAP /
INTERNSHIP_HEADER_MAP below for the exact headers expected in each block.

IMPORTANT DESIGN DECISIONS (confirmed with the project owner):
  - Company must already exist in the Company table. If a row references a
    company that isn't found (by exact, case-insensitive name match), the
    row is rejected with an error - nothing is auto-created.
  - Student matching:
      * Roll Call List rows CREATE/UPDATE the Student record (keyed on
        Enrollment No., which is the Student primary key).
      * Placement rows label this column "Registration No./Roll No." but it
        actually holds the Enrollment No. - so Placement rows match an
        EXISTING Student by exact Enrollment No., same as Internship rows.
      * Internship rows have an "Enrolment No." column and match an
        EXISTING Student by that exact value.
      If no matching student exists yet for a Placement/Internship row, the
      row is rejected with an error.
  - Because of the above, import order is always: Roll Call -> Placement ->
    Internship, regardless of the physical block order in the sheet.
"""
from dataclasses import dataclass, field

import openpyxl

from .parsing_utils import (
    clean_text,
    normalize_header,
    parse_duration_months,
    parse_flexible_date,
    parse_stipend,
)
from .models import Company, Internship, Placement, Student

PLACEMENT_MARKER = "placement-data-format"
ROLL_CALL_MARKER = "roll call list"
INTERNSHIP_MARKER = "internship data format"

# normalized excel header -> internal field key
PLACEMENT_HEADER_MAP = {
    "sr. no.": "sr_no",
    # This column is actually the student's Enrollment No. (same value used
    # everywhere else), despite being labeled "Registration No./Roll No."
    # in this block's header.
    "registration no./ roll no.": "enrollment_no",
    "degree": "degree",
    "name of the student": "student_name",
    "email id": "email",
    "contact no.": "contact_no",
    "department": "department",
    "name of the company": "company_name",
    "ctc": "ctc_lpa",
    "month of offer": "month_of_offer",
    "role of job": "role",
}

ROLL_CALL_HEADER_MAP = {
    "class & division": "class_division",
    "sr. no.": "sr_no",
    "enrollment no.": "enrollment_no",
    "roll no. & batch": "roll_no",
    "name of student": "full_name",
    "batch": "batch",
    "student contact no.": "contact_no",
    "student email id": "email",
}

# v2 template: "Name of Company with City" replaced by two separate columns.
INTERNSHIP_HEADER_MAP = {
    "email id": "email",
    "enrolment no.": "enrollment_no",
    "full name": "full_name",
    "division": "class_division",
    "source of internship": "source",
    "duration in months": "duration_months",
    "start date": "start_date",
    "end date": "end_date",
    "name of company": "company_name",
    "city": "company_city",
    "mode of internship": "mode",
    "monthly stipend (if not write unpaid)": "stipend_raw",
    "domain of the company": "company_domain",
    "contact no. of company": "company_contact_phone",
    "email id of company": "company_contact_email",
}


class TemplateStructureError(Exception):
    """Raised when the workbook itself doesn't match the expected template layout."""


@dataclass
class RowError:
    block: str
    row_number: int
    message: str

    def __str__(self):
        return f"[{self.block}] Row {self.row_number}: {self.message}"


@dataclass
class ImportPreview:
    roll_call_rows: list = field(default_factory=list)
    placement_rows: list = field(default_factory=list)
    internship_rows: list = field(default_factory=list)
    errors: list = field(default_factory=list)  # list[RowError]

    @property
    def total_valid_rows(self):
        return len(self.roll_call_rows) + len(self.placement_rows) + len(self.internship_rows)

    @property
    def has_errors(self):
        return len(self.errors) > 0


def _find_marker_row(ws, marker_text):
    for row in ws.iter_rows():
        cell = row[0]
        if cell.value and normalize_header(cell.value) == marker_text:
            return cell.row
    raise TemplateStructureError(
        f"Could not find the '{marker_text}' section. Please use the official "
        f"template and don't rename the section header rows."
    )


def _row_values(ws, row_number):
    return [c.value for c in ws[row_number]]


def _next_marker_row_after(marker_rows, current_row):
    later = [r for r in marker_rows if r > current_row]
    return min(later) if later else None


def _build_header_index(headers, header_map, block_name):
    """headers: list of raw cell values (positional). Returns {field_key: col_index}."""
    index = {}
    for col_idx, raw_header in enumerate(headers):
        key = normalize_header(raw_header)
        if key in header_map:
            index[header_map[key]] = col_idx
    missing = set(header_map.values()) - set(index.keys())
    if missing:
        raise TemplateStructureError(
            f"'{block_name}' section is missing expected column(s): {', '.join(sorted(missing))}. "
            f"Please use the official template without renaming headers."
        )
    return index


def _get(row_values, index, field_key):
    col = index.get(field_key)
    if col is None or col >= len(row_values):
        return None
    return row_values[col]


def _is_blank_row(row_values):
    return all(v is None or str(v).strip() == "" for v in row_values)


def parse_workbook(file_obj) -> ImportPreview:
    """Read the uploaded .xlsx and validate every row, WITHOUT touching the database."""
    wb = openpyxl.load_workbook(file_obj, data_only=True)
    ws = wb.worksheets[0]

    marker_positions = {
        PLACEMENT_MARKER: _find_marker_row(ws, PLACEMENT_MARKER),
        ROLL_CALL_MARKER: _find_marker_row(ws, ROLL_CALL_MARKER),
        INTERNSHIP_MARKER: _find_marker_row(ws, INTERNSHIP_MARKER),
    }
    all_marker_rows = sorted(marker_positions.values())

    preview = ImportPreview()

    # ---- Roll Call List (single-row header) ----
    rc_marker = marker_positions[ROLL_CALL_MARKER]
    rc_header_row = rc_marker + 1
    rc_index = _build_header_index(_row_values(ws, rc_header_row), ROLL_CALL_HEADER_MAP, "Roll Call List")
    rc_data_start = rc_header_row + 1
    rc_data_end = (_next_marker_row_after(all_marker_rows, rc_marker) or (ws.max_row + 1)) - 1

    for row_no in range(rc_data_start, rc_data_end + 1):
        values = _row_values(ws, row_no)
        if _is_blank_row(values):
            continue
        enrollment_no = clean_text(_get(values, rc_index, "enrollment_no"))
        full_name = clean_text(_get(values, rc_index, "full_name"))
        if not enrollment_no and not full_name:
            # Stray formatting artifact (e.g. leftover BATCH value with nothing
            # else filled in) - not real data, skip silently.
            continue
        errors_before = len(preview.errors)
        if not enrollment_no:
            preview.errors.append(RowError("Roll Call List", row_no, "Missing Enrollment No."))
        if not full_name:
            preview.errors.append(RowError("Roll Call List", row_no, "Missing Name of Student"))
        email = clean_text(_get(values, rc_index, "email"))
        if not email:
            preview.errors.append(RowError("Roll Call List", row_no, "Missing Student Email ID"))
        contact_no = clean_text(_get(values, rc_index, "contact_no"))
        if not contact_no:
            preview.errors.append(RowError("Roll Call List", row_no, "Missing Student Contact No."))
        if len(preview.errors) > errors_before:
            continue

        preview.roll_call_rows.append({
            "row_number": row_no,
            "enrollment_no": enrollment_no,
            "roll_no": clean_text(_get(values, rc_index, "roll_no")),
            "full_name": full_name,
            "email": email,
            "contact_no": contact_no,
            "batch": clean_text(_get(values, rc_index, "batch")),
            "class_division": clean_text(_get(values, rc_index, "class_division")),
        })

    # ---- Placement-Data-format (TWO-row header: "Job Details" spans 4 sub-columns) ----
    pl_marker = marker_positions[PLACEMENT_MARKER]
    header_row_1 = _row_values(ws, pl_marker + 1)
    header_row_2 = _row_values(ws, pl_marker + 2)
    max_len = max(len(header_row_1), len(header_row_2))
    header_row_1 += [None] * (max_len - len(header_row_1))
    header_row_2 += [None] * (max_len - len(header_row_2))
    # Prefer the more specific sub-header (row 2) where present, else the
    # main header (row 1) - this flattens the merged "Job Details" header.
    combined_headers = [h2 if h2 is not None else h1 for h1, h2 in zip(header_row_1, header_row_2)]
    pl_index = _build_header_index(combined_headers, PLACEMENT_HEADER_MAP, "Placement-Data-format")
    pl_data_start = pl_marker + 3
    pl_data_end = (_next_marker_row_after(all_marker_rows, pl_marker) or (ws.max_row + 1)) - 1

    for row_no in range(pl_data_start, pl_data_end + 1):
        values = _row_values(ws, row_no)
        if _is_blank_row(values):
            continue
        errors_before = len(preview.errors)
        enrollment_no = clean_text(_get(values, pl_index, "enrollment_no"))
        email = clean_text(_get(values, pl_index, "email"))
        company_name = clean_text(_get(values, pl_index, "company_name"))
        role = clean_text(_get(values, pl_index, "role"))
        month_of_offer = clean_text(_get(values, pl_index, "month_of_offer"))
        ctc_raw = _get(values, pl_index, "ctc_lpa")

        if not enrollment_no:
            preview.errors.append(RowError("Placement", row_no, "Missing Registration No./Roll No. (Enrollment No.)"))
        if not email:
            preview.errors.append(RowError("Placement", row_no, "Missing Email ID"))
        if not company_name:
            preview.errors.append(RowError("Placement", row_no, "Missing Name of the Company"))
        if not role:
            preview.errors.append(RowError("Placement", row_no, "Missing Role of JOB"))
        if not month_of_offer:
            preview.errors.append(RowError("Placement", row_no, "Missing Month of Offer"))
        ctc_lpa = None
        if ctc_raw is None or str(ctc_raw).strip() == "":
            preview.errors.append(RowError("Placement", row_no, "Missing CTC"))
        else:
            try:
                ctc_lpa = float(ctc_raw)
                if ctc_lpa < 0:
                    preview.errors.append(RowError("Placement", row_no, "CTC cannot be negative"))
            except (ValueError, TypeError):
                preview.errors.append(RowError("Placement", row_no, f"CTC '{ctc_raw}' is not a number"))

        if len(preview.errors) > errors_before:
            continue

        student = Student.objects.filter(enrollment_no=enrollment_no).first()
        if student is None:
            preview.errors.append(RowError(
                "Placement", row_no,
                f"No student found with Enrollment No. '{enrollment_no}'. Import the Roll Call List first."
            ))
            continue

        company = Company.objects.filter(name__iexact=company_name).first()
        if company is None:
            preview.errors.append(RowError(
                "Placement", row_no,
                f"Company '{company_name}' not found. Add it in Admin under Companies first, then re-upload."
            ))
            continue

        preview.placement_rows.append({
            "row_number": row_no,
            "student_enrollment_no": student.enrollment_no,
            "company_id": company.id,
            "ctc_lpa": ctc_lpa,
            "role": role,
            "month_of_offer": month_of_offer,
        })

    # ---- Internship data format (single-row header) ----
    it_marker = marker_positions[INTERNSHIP_MARKER]
    it_header_row = it_marker + 1
    it_index = _build_header_index(_row_values(ws, it_header_row), INTERNSHIP_HEADER_MAP, "Internship data format")
    it_data_start = it_header_row + 1
    it_data_end = ws.max_row

    for row_no in range(it_data_start, it_data_end + 1):
        values = _row_values(ws, row_no)
        if _is_blank_row(values):
            continue
        errors_before = len(preview.errors)
        enrollment_no = clean_text(_get(values, it_index, "enrollment_no"))
        company_name = clean_text(_get(values, it_index, "company_name"))
        source = clean_text(_get(values, it_index, "source"))
        mode = clean_text(_get(values, it_index, "mode"))
        duration_raw = _get(values, it_index, "duration_months")

        if not enrollment_no:
            preview.errors.append(RowError("Internship", row_no, "Missing Enrolment No."))
        if not company_name:
            preview.errors.append(RowError("Internship", row_no, "Missing Name of Company"))
        if not source:
            preview.errors.append(RowError("Internship", row_no, "Missing Source of Internship"))
        if not mode:
            preview.errors.append(RowError("Internship", row_no, "Missing Mode of Internship"))
        duration_months = parse_duration_months(duration_raw)
        if duration_months is None:
            preview.errors.append(RowError("Internship", row_no, f"Could not read Duration in Months from '{duration_raw}'"))

        if len(preview.errors) > errors_before:
            continue

        student = Student.objects.filter(enrollment_no=enrollment_no).first()
        if student is None:
            preview.errors.append(RowError(
                "Internship", row_no,
                f"No student found with Enrolment No. '{enrollment_no}'. Import the Roll Call List first."
            ))
            continue

        company = Company.objects.filter(name__iexact=company_name).first()
        if company is None:
            preview.errors.append(RowError(
                "Internship", row_no,
                f"Company '{company_name}' not found. Add it in Admin under Companies first, then re-upload."
            ))
            continue

        is_paid, stipend_amount = parse_stipend(_get(values, it_index, "stipend_raw"))

        preview.internship_rows.append({
            "row_number": row_no,
            "student_enrollment_no": student.enrollment_no,
            "company_id": company.id,
            "source": source,
            "duration_months": str(duration_months),
            "start_date": parse_flexible_date(_get(values, it_index, "start_date")),
            "end_date": parse_flexible_date(_get(values, it_index, "end_date")),
            "mode": mode,
            "is_paid": is_paid,
            "stipend_amount": stipend_amount,
        })

    return preview


def commit_preview(preview: ImportPreview):
    """
    Writes validated rows to the DB. Only call this on rows that already
    passed parse_workbook() validation - it re-fetches FKs by the same keys
    used during preview rather than trusting stale in-memory objects.
    Returns a dict of counts.
    """
    counts = {"students": 0, "placements": 0, "internships": 0}

    for row in preview.roll_call_rows:
        Student.objects.update_or_create(
            enrollment_no=row["enrollment_no"],
            defaults={
                "roll_no": row["roll_no"],
                "full_name": row["full_name"],
                "email": row["email"],
                "contact_no": row["contact_no"],
                "batch": row["batch"] or "",
                "class_division": row["class_division"],
            },
        )
        counts["students"] += 1

    for row in preview.placement_rows:
        student = Student.objects.get(enrollment_no=row["student_enrollment_no"])
        company = Company.objects.get(id=row["company_id"])
        Placement.objects.update_or_create(
            student=student, company=company,
            defaults={
                "ctc_lpa": row["ctc_lpa"],
                "role": row["role"],
                "month_of_offer": row["month_of_offer"],
            },
        )
        counts["placements"] += 1

    for row in preview.internship_rows:
        student = Student.objects.get(enrollment_no=row["student_enrollment_no"])
        company = Company.objects.get(id=row["company_id"])
        Internship.objects.update_or_create(
            student=student, company=company,
            defaults={
                "source": row["source"],
                "duration_months": row["duration_months"],
                "start_date": row["start_date"],
                "end_date": row["end_date"],
                "mode": row["mode"],
                "is_paid": row["is_paid"],
                "stipend_amount": row["stipend_amount"],
            },
        )
        counts["internships"] += 1

    return counts