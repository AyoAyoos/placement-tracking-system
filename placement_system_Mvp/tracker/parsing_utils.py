"""Small, dependency-free parsing helpers for messy spreadsheet input."""
import re
from datetime import date, datetime

_DURATION_NUMBER_RE = re.compile(r"(\d+(?:\.\d+)?)")

_DATE_FORMATS = ("%m/%d/%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%m-%d-%Y")


def parse_stipend(raw_value):
    """
    Split a free-text stipend cell into (is_paid: bool, stipend_amount: int|None).
    Accepts numbers, numeric strings, or the literal text "Unpaid" (case-insensitive).
    Returns (True, None) with an unparseable non-empty value, so the row still
    imports but the amount is left blank for a human to fill in later.
    """
    if raw_value is None or str(raw_value).strip() == "":
        return True, None

    raw = str(raw_value).strip()
    if raw.lower() == "unpaid":
        return False, None

    try:
        return True, int(float(raw))
    except (ValueError, TypeError):
        return True, None


def parse_duration_months(raw_value):
    """
    Extract a whole number of months from strings like "6 Months", "6", 6, "6.0".
    Returns None if no number could be found.
    """
    if raw_value is None:
        return None
    if isinstance(raw_value, (int, float)):
        return int(raw_value)
    match = _DURATION_NUMBER_RE.search(str(raw_value))
    if not match:
        return None
    return int(float(match.group(1)))


def parse_flexible_date(raw_value):
    """
    Accepts a datetime/date already parsed by openpyxl, or a text date string
    in one of a few common formats. Returns a date, or None if blank/unparseable.
    """
    if raw_value is None or str(raw_value).strip() == "":
        return None
    if isinstance(raw_value, datetime):
        return raw_value.date()
    if isinstance(raw_value, date):
        return raw_value

    raw = str(raw_value).strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def normalize_header(value):
    """Collapse whitespace and lowercase a header cell for reliable matching."""
    if value is None:
        return None
    return " ".join(str(value).strip().split()).lower()


def clean_text(value):
    """Trim a text cell; returns None for blank/None cells instead of ''."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None