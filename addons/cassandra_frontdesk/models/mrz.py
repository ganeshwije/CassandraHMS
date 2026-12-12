"""Passport machine-readable zone (ICAO 9303, TD3: two lines of 44 characters).

Passport readers at the desk type the two lines like a keyboard, so the same
parser serves a reader, a pasted text or OCR from a photo.
"""
import re
from datetime import date

WEIGHTS = (7, 3, 1)


def check_digit(text):
    total = 0
    for i, ch in enumerate(text):
        if ch == "<":
            value = 0
        elif ch.isdigit():
            value = int(ch)
        else:
            value = ord(ch) - 55  # A=10 ... Z=35
        total += value * WEIGHTS[i % 3]
    return str(total % 10)


def _date(yymmdd, today, future):
    yy, mm, dd = int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:6])
    century = 2000 if future or yy <= today.year % 100 else 1900
    return date(century + yy, mm, dd)


def parse(text, today=None):
    """Return a dict of fields, or ``{"error": message}``."""
    today = today or date.today()
    lines = [re.sub(r"[^A-Z0-9<]", "", ln.upper()) for ln in (text or "").splitlines()]
    lines = [ln for ln in lines if ln]
    if len(lines) == 1 and len(lines[0]) >= 88:
        lines = [lines[0][:44], lines[0][44:88]]
    if len(lines) < 2 or len(lines[0]) < 44 or len(lines[1]) < 44:
        return {"error": "Need the two 44-character lines at the bottom of the passport photo page."}
    a, b = lines[0][:44], lines[1][:44]
    if a[0] != "P":
        return {"error": "Line 1 should start with P (passport)."}
    names = a[5:].split("<<", 1)
    surname = names[0].replace("<", " ").strip()
    given = (names[1] if len(names) > 1 else "").replace("<", " ").strip()
    number, nationality, dob, sex, expiry, personal = b[0:9], b[10:13], b[13:19], b[20], b[21:27], b[28:42]
    checks = {
        "number": check_digit(number) == b[9],
        "birth": check_digit(dob) == b[19],
        "expiry": check_digit(expiry) == b[27],
        "overall": check_digit(b[0:10] + b[13:20] + b[21:43]) == b[43],
    }
    try:
        birth_date = _date(dob, today, future=False)
        expiry_date = _date(expiry, today, future=True)
    except ValueError:
        return {"error": "The dates in the MRZ cannot be read: re-scan the passport."}
    return {
        "surname": surname,
        "given_names": given,
        "number": number.replace("<", ""),
        "nationality": nationality,
        "issuer": a[2:5],
        "birth_date": birth_date,
        "sex": {"M": "m", "F": "f"}.get(sex, "x"),
        "expiry": expiry_date,
        "checks": checks,
        "valid": all(checks.values()),
        "lines": (a, b),
    }


def make(surname, given, number, nationality, dob, sex, expiry):
    """Build a TD3 MRZ (used by the tests and the training sample)."""
    pad = lambda s, n: (s + "<" * n)[:n]
    l1 = pad("P<" + nationality + surname.upper().replace(" ", "<") + "<<" + given.upper().replace(" ", "<"), 44)
    no, pers = pad(number, 9), pad("", 14)
    l2 = no + check_digit(no) + nationality + dob + check_digit(dob) + sex + expiry + check_digit(expiry) + pers + check_digit(pers)
    comp = no + check_digit(no) + dob + check_digit(dob) + expiry + check_digit(expiry) + pers + check_digit(pers)
    return l1 + "\n" + l2 + check_digit(comp)
