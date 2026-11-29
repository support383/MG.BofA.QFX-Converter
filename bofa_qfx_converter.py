import streamlit as st
import pandas as pd
import hashlib
import io
import os
import re
from datetime import datetime, timedelta

st.set_page_config(
    page_title="MoneyGrit. Bank Statement Converter",
    page_icon="https://moneygrit.com/wp-content/uploads/2026/06/MG-Favcicon.png",
    layout="centered"
)

# ── Styling ──────────────────────────────────────────────────────────────────
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Lora:ital,wght@0,400;0,600;1,400&family=Source+Sans+3:wght@400;600&display=swap');

[data-testid="stAppViewContainer"] {
    background: #f9f7f4 !important;
    font-family: 'Source Sans 3', sans-serif;
}
[data-testid="stHeader"] { background: transparent !important; }

.mg-header {
    text-align: center;
    padding: 2rem 0 1rem 0;
    border-bottom: 2px solid #45668e;
    margin-bottom: 2rem;
}
.mg-logo-text {
    font-family: 'Lora', Georgia, serif;
    font-size: 2rem;
    color: #45668e;
    font-weight: 600;
    letter-spacing: 0.02em;
}
.mg-tool-title {
    font-family: 'Lora', Georgia, serif;
    font-size: 1.4rem;
    color: #2c3e50;
    margin-top: 0.5rem;
    font-weight: 400;
}
[data-testid="stFileUploader"] {
    background: #ffffff;
    border: 2px dashed #45668e;
    border-radius: 10px;
    padding: 1rem;
}
.stDownloadButton > button {
    background: #45668e !important;
    color: #ffffff !important;
    border: none !important;
    font-family: 'Source Sans 3', sans-serif !important;
    font-weight: 600 !important;
    font-size: 15px !important;
    border-radius: 6px !important;
    padding: 0.6rem 1.6rem !important;
    width: 100%;
    margin-top: 1rem;
}
.format-badge {
    display: inline-block;
    background: #e8eef5;
    color: #45668e;
    font-size: 12px;
    font-weight: 600;
    padding: 2px 10px;
    border-radius: 12px;
    margin-right: 6px;
}
.format-badge.unknown { background: #f1f3f4; color: #5f6368; }
.result-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 12px 0;
    border-bottom: 1px solid #d8e0e8;
    font-size: 14px;
}
.txn-count { font-weight: 600; color: #2e7d52; }
.txn-error { font-weight: 600; color: #c5221f; }
.mg-footer {
    text-align: center;
    margin-top: 3rem;
    padding-top: 1.5rem;
    border-top: 1px solid #d8e0e8;
    font-size: 0.8rem;
    color: #8a9ab0;
}
.mg-footer a { color: #45668e; text-decoration: none; }
</style>
""", unsafe_allow_html=True)


# ── Normalization & FITID Helpers ─────────────────────────────────────────────

def normalize_desc(s):
    if not s:
        return ''
    s = str(s).strip().upper()
    s = re.sub(r'\s+', ' ', s)
    return s


def make_fitid_hash(date_str, amount, description):
    key = f"{date_str}|{amount:.2f}|{normalize_desc(description)[:40]}"
    return hashlib.md5(key.encode()).hexdigest()[:16].upper()


# ── Format Detection ──────────────────────────────────────────────────────────

def detect_format(filename, content_bytes):
    for enc in ['utf-8', 'latin-1', 'cp1252']:
        try:
            text = content_bytes.decode(enc)
            break
        except:
            text = None
    if not text:
        return 'unknown', None

    first_lines = text[:500]
    header_line = first_lines.lstrip('﻿').replace('\r', '\n').split('\n')[0].strip().replace('"', '')

    macys_lines = [l for l in text.lstrip('\ufeff').replace('\r', '').split('\n')[:5] if l.strip()]
    if macys_lines and all(l.count('\t') == 3 for l in macys_lines):
        try:
            for l in macys_lines:
                f = l.split('\t')
                datetime.strptime(f[0].strip(), '%m/%d/%Y')
                float(f[1].replace('$', '').replace(',', '').strip())
            return 'macys', text
        except:
            pass

    if ';' in first_lines and 'ID;Status;Direction' in first_lines:
        return 'wise', text
    if 'CardHolder Name' in first_lines and 'Reference ID' in first_lines:
        return 'bofa-business', text
    if 'Posted Date' in first_lines and 'Reference Number' in first_lines and 'Payee' in first_lines:
        return 'bofa-cc', text
    if 'Transaction Date' in first_lines and 'Post Date' in first_lines and 'Memo' in first_lines:
        return 'chase', text
    if 'Transaction Date' in first_lines and 'Posted Date' in first_lines and 'Debit' in first_lines and 'Credit' in first_lines:
        return 'capital-one', text
    if 'Transaction Date' in first_lines and 'Posted Date' in first_lines and 'Description' in first_lines and 'Address' not in first_lines and 'Running' not in first_lines:
        return 'bilt', text
    if 'Trans. Date' in first_lines and 'Post Date' in first_lines and 'Description' in first_lines:
        return 'discover', text
    if 'Credit Debit Indicator' in first_lines and 'Posting Date' in first_lines:
        return 'navy-federal', text
    if 'Current balance' in first_lines and 'Status' in first_lines and 'Type' in first_lines:
        return 'sofi', text
    if header_line.replace(' ', '').lower() == 'transactiondate,description,type,amount':
        return 'type-amount-cc', text
    if 'Running Bal' in first_lines or ('Date,Description,Amount' in first_lines.replace(' ', '')):
        return 'bofa-checking', text
    if 'Date' in first_lines and 'Amount' in first_lines:
        return 'generic', text

    import csv as _csv, io as _io
    try:
        premier_rows = [r for r in list(_csv.reader(_io.StringIO(text.lstrip('\ufeff'))))[:5] if r]
        if premier_rows and all(len(r) == 4 for r in premier_rows):
            from datetime import datetime as _dt
            for r in premier_rows:
                _dt.strptime(r[0].strip(), '%m/%d/%Y')
                float(r[2].strip())
            return 'premier', text
    except:
        pass
    try:
        sample_rows = list(_csv.reader(_io.StringIO(text)))[:3]
        if all(len(r) == 5 and r[2].strip() in ('*', '') for r in sample_rows if r):
            try:
                from datetime import datetime as _dt
                _dt.strptime(sample_rows[0][0].strip(), '%m/%d/%Y')
                float(sample_rows[0][1].strip())
                return 'wells-fargo', text
            except:
                pass
    except:
        pass

    return 'unknown', text


# ── Parsers ───────────────────────────────────────────────────────────────────

def parse_date(s, formats=None):
    if not formats:
        formats = ['%m/%d/%Y', '%Y-%m-%d', '%m/%d/%y', '%d/%m/%Y', '%Y%m%d']
    s = str(s).strip()
    if ' ' in s:
        s = s.split(' ')[0]
    for fmt in formats:
        try:
            return datetime.strptime(s, fmt)
        except:
            pass
    raise ValueError(f"Cannot parse date: {s!r}")


def normalize_amount(val):
    return float(str(val).replace(',', '').replace('$', '').strip())


def parse_type_amount_cc(text, filename):
    """Legacy credit card CSV: Transaction Date, Description, Type, Amount.
    Type is 'Posted' or 'PENDING'. Charges are positive, payments negative,
    so signs are flipped for MoneyGrit. Pending rows and $0.00 rows are skipped
    (pending rows reappear later as posted with a different date and description,
    which would create duplicates)."""
    rows = []
    import csv
    lines = text.lstrip('﻿').replace('\r\n', '\n').replace('\r', '\n').split('\n')
    reader = csv.DictReader(lines)
    for row in reader:
        row = {(k or '').strip(): (v or '') for k, v in row.items()}
        date_str = row.get('Transaction Date', '').strip()
        desc     = row.get('Description', '').strip()
        amt_str  = row.get('Amount', '').strip()
        status   = row.get('Type', '').strip().lower()

        if status and status != 'posted':
            continue
        if not date_str or not amt_str or not desc:
            continue
        try:
            date_obj = parse_date(date_str)
            amount   = -normalize_amount(amt_str)
            if amount == 0:
                continue
            fitid = make_fitid_hash(date_obj.strftime('%Y%m%d'), amount, desc)
            rows.append({
                'date':        date_obj,
                'amount':      amount,
                'description': desc,
                'fitid':       fitid,
                'memo':        ''
            })
        except:
            continue
    return rows


def parse_macys(text, filename):
    """Macy's credit card export: tab-separated, no header row:
    Date, Amount ($), Description, Category.
    Charges are positive, payments negative, so signs are flipped for MoneyGrit.
    $0.00 rows are skipped."""
    rows = []
    for line in text.lstrip('\ufeff').replace('\r', '').split('\n'):
        f = line.split('\t')
        if len(f) < 3:
            continue
        try:
            date_obj = parse_date(f[0].strip())
            amount   = -normalize_amount(f[1])
            desc     = re.sub(r'\s+', ' ', f[2]).strip()
            memo     = f[3].strip() if len(f) > 3 else ''
            if not desc or amount == 0:
                continue
            fitid = make_fitid_hash(date_obj.strftime('%Y%m%d'), amount, desc)
            rows.append({
                'date':        date_obj,
                'amount':      amount,
                'description': desc,
                'fitid':       fitid,
                'memo':        memo
            })
        except:
            continue
    return rows


def parse_premier(text, filename):
    """First PREMIER Bank credit card CSV, no header row:
    Date, Reference Number, Amount, Description.
    Charges are positive, payments negative, so signs are flipped for MoneyGrit.
    $0.00 rows are skipped. Reference Number is used as the FITID when present;
    rows without one (interest, late fees) fall back to the hash."""
    rows = []
    import csv
    reader = csv.reader(text.lstrip('\ufeff').splitlines())
    for row in reader:
        if len(row) < 4:
            continue
        try:
            date_obj = parse_date(row[0].strip())
            ref      = row[1].strip()
            amount   = -normalize_amount(row[2])
            desc     = re.sub(r'\s+', ' ', row[3]).strip()
            desc     = re.sub(r' D$', '', desc)
            if not desc or amount == 0:
                continue
            if ref and len(ref) > 5:
                fitid = ref[:22]
            else:
                fitid = make_fitid_hash(date_obj.strftime('%Y%m%d'), amount, desc)
            rows.append({
                'date':        date_obj,
                'amount':      amount,
                'description': desc,
                'fitid':       fitid,
                'memo':        ''
            })
        except:
            continue
    return rows


def parse_navy_federal(text, filename):
    """Navy Federal Credit Union: Posting Date, Transaction Date, Amount,
    Credit Debit Indicator, Description. Works for both checking and credit cards."""
    rows = []
    import csv
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    reader = csv.DictReader(lines)
    for row in reader:
        date_str = (row.get('Posting Date') or row.get('Transaction Date', '')).strip()
        desc     = row.get('Description', '').strip()
        amt_str  = row.get('Amount', '').strip()
        indicator = row.get('Credit Debit Indicator', '').strip().lower()

        if not date_str or not amt_str or not desc:
            continue
        try:
            date_obj = parse_date(date_str)
            amount   = normalize_amount(amt_str)

            # Apply sign based on Credit Debit Indicator
            if 'debit' in indicator:
                amount = -abs(amount)
            else:
                amount = abs(amount)

            fitid = make_fitid_hash(date_obj.strftime('%Y%m%d'), amount, desc)
            rows.append({
                'date':        date_obj,
                'amount':      amount,
                'description': desc,
                'fitid':       fitid,
                'memo':        row.get('Category', '').strip()
            })
        except:
            continue
    return rows


def parse_sofi(text, filename):
    """SoFi: Date, Description, Type, Amount, Current balance, Status"""
    rows = []
    import csv
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    reader = csv.DictReader(lines)
    for row in reader:
        date_str = row.get('Date', '').strip()
        desc     = row.get('Description', '').strip()
        amt_str  = row.get('Amount', '').strip()
        status   = row.get('Status', '').strip().lower()

        if status and status != 'posted':
            continue
        if not date_str or not amt_str or not desc:
            continue
        try:
            date_obj = parse_date(date_str)
            amount   = normalize_amount(amt_str)
            fitid    = make_fitid_hash(date_obj.strftime('%Y%m%d'), amount, desc)
            rows.append({
                'date':        date_obj,
                'amount':      amount,
                'description': desc,
                'fitid':       fitid,
                'memo':        row.get('Type', '').strip()
            })
        except:
            continue
    return rows


def parse_bofa_cc(text, filename):
    rows = []
    lines = text.replace('\r\r\n', '\n').replace('\r\n', '\n').replace('\r', '\n').split('\n')
    header_idx = None
    for i, line in enumerate(lines):
        if line.startswith('Posted Date') and 'Reference Number' in line:
            header_idx = i
            break
    if header_idx is None:
        raise ValueError("Could not find header row")
    import csv
    reader = csv.DictReader(lines[header_idx:])
    for row in reader:
        if not row.get('Posted Date', '').strip():
            continue
        try:
            date_obj = parse_date(row['Posted Date'])
            amount = normalize_amount(row['Amount'])
            payee = row.get('Payee', '').strip().strip('"')
            ref = row.get('Reference Number', '').strip()
            if ref and len(ref) > 5:
                fitid = ref[:22]
            else:
                fitid = make_fitid_hash(date_obj.strftime('%Y%m%d'), amount, payee)
            rows.append({
                'date': date_obj,
                'amount': amount,
                'description': payee,
                'fitid': fitid,
                'memo': row.get('Address', '').strip()
            })
        except Exception:
            continue
    return rows


def parse_bofa_checking(text, filename):
    rows = []
    lines = text.replace('\r\r\n', '\n').replace('\r\n', '\n').replace('\r', '\n').split('\n')
    header_idx = None
    skip_descs = {'beginning balance', 'total credits', 'total debits', 'ending balance'}
    for i, line in enumerate(lines):
        stripped = line.strip().lower()
        if stripped.startswith('date,') and 'description' in stripped and 'amount' in stripped:
            header_idx = i
            break
    if header_idx is None:
        raise ValueError("Could not find transaction header row")
    import csv
    reader = csv.DictReader(lines[header_idx:])
    for row in reader:
        date_str = row.get('Date', '').strip()
        desc = row.get('Description', '').strip().strip('"')
        amt_str = row.get('Amount', '').strip()
        if not date_str or not amt_str:
            continue
        if any(s in desc.lower() for s in skip_descs):
            continue
        try:
            date_obj = parse_date(date_str)
            amount = normalize_amount(amt_str)
            fitid = make_fitid_hash(date_obj.strftime('%Y%m%d'), amount, desc)
            rows.append({
                'date': date_obj,
                'amount': amount,
                'description': desc,
                'fitid': fitid,
                'memo': ''
            })
        except:
            continue
    return rows


def parse_bofa_business(text, filename):
    rows = []
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    header_idx = None
    for i, line in enumerate(lines):
        if 'CardHolder Name' in line and 'Reference ID' in line:
            header_idx = i
            break
    if header_idx is None:
        raise ValueError("Could not find header row")
    import csv
    reader = csv.DictReader(lines[header_idx:])
    for row in reader:
        date_str = row.get('Posting Date', '').strip()
        desc = row.get('Description', '').strip().strip('"')
        amt_str = row.get('Amount', '').strip()
        ref = row.get('Reference ID', '').strip()
        if not date_str or not amt_str or not desc:
            continue
        try:
            date_obj = parse_date(date_str)
            amount = normalize_amount(amt_str)
            txn_type = row.get('Transaction Type', '').strip().upper()
            if ref.startswith('Ref:'):
                ref = ref[4:].strip()
            if txn_type == 'D':
                amount = -abs(amount)
            elif txn_type == 'C':
                amount = abs(amount)
            else:
                amount = -abs(amount)
            ref_hint = ref[:12] if ref and len(ref) > 5 else ''
            fitid = make_fitid_hash(date_obj.strftime('%Y%m%d'), amount, desc) if not ref_hint else ref[:22]
            rows.append({
                'date': date_obj,
                'amount': amount,
                'description': desc,
                'fitid': fitid,
                'memo': row.get('Merchant Category', '').strip()
            })
        except:
            continue
    return rows


def parse_chase(text, filename):
    rows = []
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    import csv
    reader = csv.DictReader(lines)
    for row in reader:
        date_str = (row.get('Transaction Date') or row.get('Post Date', '')).strip()
        desc = row.get('Description', '').strip()
        amt_str = row.get('Amount', '').strip()
        if not date_str or not amt_str or not desc:
            continue
        try:
            date_obj = parse_date(date_str)
            amount = normalize_amount(amt_str)
            fitid = make_fitid_hash(date_obj.strftime('%Y%m%d'), amount, desc)
            rows.append({
                'date': date_obj,
                'amount': amount,
                'description': desc,
                'fitid': fitid,
                'memo': row.get('Category', '').strip()
            })
        except:
            continue
    return rows


def parse_bilt(text, filename):
    rows = []
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    import csv
    reader = csv.DictReader(lines)
    for row in reader:
        date_str = (row.get('Posted Date') or row.get('Transaction Date', '')).strip()
        desc = row.get('Description', '').strip()
        amt_str = row.get('Amount', '').strip()
        if not date_str or not amt_str or not desc:
            continue
        date_obj = None
        for fmt in ['%m/%d/%Y', '%m/%d/%y', '%Y-%m-%d']:
            try:
                date_obj = datetime.strptime(date_str, fmt)
                break
            except:
                pass
        if date_obj is None:
            try:
                parts = date_str.split('/')
                date_obj = datetime(int(parts[2]), int(parts[0]), int(parts[1]))
            except:
                continue
        try:
            amount = normalize_amount(amt_str)
            if 'payment' in desc.lower() or 'bilt rewards' in desc.lower():
                amount = abs(amount)
            elif amount < 0:
                amount = abs(amount)
            else:
                amount = -abs(amount)
            fitid = make_fitid_hash(date_obj.strftime('%Y%m%d'), amount, desc)
            rows.append({
                'date': date_obj,
                'amount': amount,
                'description': desc,
                'fitid': fitid,
                'memo': row.get('Category', '').strip()
            })
        except:
            continue
    return rows


def parse_wise(text, filename, use_source_amount=True):
    rows = []
    import csv
    reader = csv.DictReader(io.StringIO(text), delimiter=';')
    for row in reader:
        txn_id = row.get('ID', '').strip()
        status = row.get('Status', '').strip().upper()
        direction = row.get('Direction', '').strip().upper()
        if status == 'CANCELLED':
            src_amt = row.get('Source amount (after fees)', '').strip()
            if not src_amt or src_amt == '0' or src_amt == '0.00':
                continue
        date_str = row.get('Created on', '').strip()
        if not date_str:
            continue
        try:
            date_obj = parse_date(date_str)
        except:
            continue
        if direction == 'IN':
            merchant = row.get('Source name', '').strip() or 'Transfer In'
        else:
            merchant = row.get('Target name', '').strip() or 'Transfer Out'
        try:
            if use_source_amount:
                amt_str = row.get('Source amount (after fees)', '').strip()
                currency = row.get('Source currency', 'EUR').strip()
            else:
                amt_str = row.get('Target amount (after fees)', '').strip()
                currency = row.get('Target currency', 'EUR').strip()
            if not amt_str:
                continue
            amount = float(amt_str)
        except:
            continue
        if direction == 'OUT':
            amount = -abs(amount)
        else:
            amount = abs(amount)
        fitid = txn_id.replace('-', '')[:22]
        if not fitid:
            fitid = make_fitid_hash(date_obj.strftime('%Y%m%d'), amount, merchant)
        memo = row.get('Category', '').strip()
        if row.get('Reference', '').strip():
            memo = f"{memo} | {row['Reference'].strip()}" if memo else row['Reference'].strip()
        rows.append({
            'date': date_obj,
            'amount': amount,
            'description': merchant,
            'fitid': fitid,
            'memo': memo,
            'currency': currency
        })
    return rows


def parse_capital_one(text, filename):
    rows = []
    import csv
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    reader = csv.DictReader(lines)
    for row in reader:
        date_str = (row.get('Posted Date') or row.get('Transaction Date', '')).strip()
        desc = row.get('Description', '').strip()
        debit = row.get('Debit', '').strip()
        credit = row.get('Credit', '').strip()
        if not date_str or not desc:
            continue
        try:
            date_obj = parse_date(date_str)
            if debit:
                amount = -abs(normalize_amount(debit))
            elif credit:
                amount = abs(normalize_amount(credit))
            else:
                continue
            fitid = make_fitid_hash(date_obj.strftime('%Y%m%d'), amount, desc)
            rows.append({
                'date': date_obj,
                'amount': amount,
                'description': desc,
                'fitid': fitid,
                'memo': row.get('Category', '').strip()
            })
        except:
            continue
    return rows


def parse_discover(text, filename):
    rows = []
    import csv
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    reader = csv.DictReader(lines)
    for row in reader:
        date_str = (row.get('Trans. Date') or row.get('Post Date', '')).strip()
        desc = row.get('Description', '').strip().strip('"')
        amt_str = row.get('Amount', '').strip()
        if not date_str or not amt_str or not desc:
            continue
        try:
            date_obj = parse_date(date_str)
            amount = normalize_amount(amt_str)
            amount = -amount
            fitid = make_fitid_hash(date_obj.strftime('%Y%m%d'), amount, desc)
            rows.append({
                'date': date_obj,
                'amount': amount,
                'description': desc,
                'fitid': fitid,
                'memo': row.get('Category', '').strip()
            })
        except:
            continue
    return rows


def parse_wells_fargo(text, filename):
    rows = []
    import csv
    reader = csv.reader(text.splitlines())
    for row in reader:
        if len(row) < 5:
            continue
        try:
            date_obj = parse_date(row[0].strip())
            amount = normalize_amount(row[1].strip())
            desc = row[4].strip()
            if not desc:
                continue
            fitid = make_fitid_hash(date_obj.strftime('%Y%m%d'), amount, desc)
            rows.append({
                'date': date_obj,
                'amount': amount,
                'description': desc,
                'fitid': fitid,
                'memo': ''
            })
        except:
            continue
    return rows


# ── PDF Statements ────────────────────────────────────────────────────────────

def pdf_to_text(content_bytes):
    import pdfplumber
    with pdfplumber.open(io.BytesIO(content_bytes)) as pdf:
        return '\n'.join((page.extract_text() or '') for page in pdf.pages)


def _money(s):
    return float(s.replace('$', '').replace(',', '').strip())


def parse_credit_one_pdf(text):
    """Credit One Bank credit card PDF statement.
    Transaction lines look like:
      [Reference Number] MM/DD MM/DD Description Amount
    Dates have no year, so the year comes from the statement period
    (a December transaction on a January statement gets the prior year).
    Charges are positive, payments negative, so signs are flipped for MoneyGrit.
    Returns (rows, check) where check compares the transactions found against
    Previous Balance minus New Balance."""
    period = re.search(
        r'([A-Z][a-z]+ \d{1,2}, \d{4}) to ([A-Z][a-z]+ \d{1,2}, \d{4})', text)
    if not period:
        raise ValueError("Could not find the statement period in this PDF")
    close_date = datetime.strptime(period.group(2), '%B %d, %Y')

    line_re = re.compile(
        r'^(?:([A-Z0-9]{10,})\s+)?(\d{2})/(\d{2})\s+\d{2}/\d{2}\s+(.+?)\s+(-?\$?[\d,]+\.\d{2})$')

    rows = []
    for line in text.split('\n'):
        m = line_re.match(line.strip())
        if not m:
            continue
        ref, mm, dd, desc, amt = m.groups()
        month, day = int(mm), int(dd)
        year = close_date.year - 1 if month > close_date.month else close_date.year
        try:
            date_obj = datetime(year, month, day)
        except ValueError:
            continue
        amount = -_money(amt)
        desc = re.sub(r'\s+', ' ', desc).strip()
        if amount == 0 or not desc:
            continue
        if ref and len(ref) > 5:
            fitid = ref[:22]
        else:
            fitid = make_fitid_hash(date_obj.strftime('%Y%m%d'), amount, desc)
        rows.append({
            'date':        date_obj,
            'amount':      amount,
            'description': desc,
            'fitid':       fitid,
            'memo':        ''
        })

    check = None
    prev_m = re.search(r'Previous Balance\s+\$?([\d,]+\.\d{2})', text)
    new_m  = re.search(r'New Balance\s+\$?([\d,]+\.\d{2})', text)
    if prev_m and new_m:
        expected = round(_money(prev_m.group(1)) - _money(new_m.group(1)), 2)
        found    = round(sum(r['amount'] for r in rows), 2)
        check = (expected, found)
    return rows, check


PDF_PARSERS = [
    # (text that identifies the bank, format key, parser)
    ('CREDIT ONE BANK', 'credit-one-pdf', parse_credit_one_pdf),
]


# ── QFX Builder ───────────────────────────────────────────────────────────────

def build_qfx(transactions, account_id="UNKNOWN", bank_id="000000000", currency="USD"):
    now = datetime.now().strftime('%Y%m%d%H%M%S')
    if not transactions:
        raise ValueError("No transactions to convert")
    dates = [t['date'] for t in transactions]
    start = min(dates).strftime('%Y%m%d') + '000000'
    end = max(dates).strftime('%Y%m%d') + '000000'
    lines = [
        'OFXHEADER:100', 'DATA:OFXSGML', 'VERSION:102', 'SECURITY:NONE',
        'ENCODING:USASCII', 'CHARSET:1252', 'COMPRESSION:NONE',
        'OLDFILEUID:NONE', 'NEWFILEUID:NONE', '',
        '<OFX>', '<SIGNONMSGSRSV1>', '<SONRS>', '<STATUS>',
        '<CODE>0</CODE>', '<SEVERITY>INFO</SEVERITY>', '</STATUS>',
        f'<DTSERVER>{now}</DTSERVER>', '<LANGUAGE>ENG</LANGUAGE>',
        '</SONRS>', '</SIGNONMSGSRSV1>', '<BANKMSGSRSV1>', '<STMTTRNRS>',
        '<TRNUID>1001</TRNUID>', '<STATUS>', '<CODE>0</CODE>',
        '<SEVERITY>INFO</SEVERITY>', '</STATUS>', '<STMTRS>',
        f'<CURDEF>{currency}</CURDEF>', '<BANKACCTFROM>',
        f'<BANKID>{bank_id}</BANKID>', f'<ACCTID>{account_id}</ACCTID>',
        '<ACCTTYPE>CHECKING</ACCTTYPE>', '</BANKACCTFROM>', '<BANKTRANLIST>',
        f'<DTSTART>{start}</DTSTART>', f'<DTEND>{end}</DTEND>',
    ]
    for t in transactions:
        ttype = 'CREDIT' if t['amount'] >= 0 else 'DEBIT'
        date_str = t['date'].strftime('%Y%m%d') + '000000'
        desc = t['description'][:32].replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        memo = t.get('memo', '')[:64].replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        lines += [
            '<STMTTRN>', f'<TRNTYPE>{ttype}</TRNTYPE>',
            f'<DTPOSTED>{date_str}</DTPOSTED>', f'<TRNAMT>{t["amount"]:.2f}</TRNAMT>',
            f'<FITID>{t["fitid"]}</FITID>', f'<NAME>{desc}</NAME>',
        ]
        if memo:
            lines.append(f'<MEMO>{memo}</MEMO>')
        lines.append('</STMTTRN>')
    lines += [
        '</BANKTRANLIST>', '</STMTRS>', '</STMTTRNRS>', '</BANKMSGSRSV1>', '</OFX>',
    ]
    return '\n'.join(lines)


# ── Format Labels & Parser Registry ──────────────────────────────────────────

FORMAT_LABELS = {
    'navy-federal':   ('Navy Federal',        'navy'),
    'sofi':           ('SoFi',                'sofi'),
    'bofa-cc':        ('BofA Credit Card',    'bofa-cc'),
    'bofa-checking':  ('BofA Checking',       'bofa-chk'),
    'bofa-business':  ('BofA Business Card',  'bofa-chk'),
    'chase':          ('Chase',               'chase'),
    'bilt':           ('BILT Rewards',        'bilt'),
    'wise':           ('Wise',                'wise'),
    'generic':        ('Generic CSV',         'unknown'),
    'capital-one':    ('Capital One',         'chase'),
    'discover':       ('Discover',            'chase'),
    'wells-fargo':    ('Wells Fargo',         'wells'),
    'type-amount-cc': ('Legacy',              'chase'),
    'premier':        ('Premier',             'chase'),
    'macys':          ("Macy's",              'chase'),
    'credit-one-pdf': ('Credit One PDF',      'chase'),
    'unknown':        ('Unknown Format',      'unknown'),
}

PARSERS = {
    'navy-federal':   parse_navy_federal,
    'sofi':           parse_sofi,
    'bofa-cc':        parse_bofa_cc,
    'bofa-checking':  parse_bofa_checking,
    'bofa-business':  parse_bofa_business,
    'chase':          parse_chase,
    'bilt':           parse_bilt,
    'capital-one':    parse_capital_one,
    'discover':       parse_discover,
    'wells-fargo':    parse_wells_fargo,
    'type-amount-cc': parse_type_amount_cc,
    'premier':        parse_premier,
    'macys':          parse_macys,
}


# ── RBC QFX Repair ────────────────────────────────────────────────────────────

def repair_rbc_qfx(content_bytes):
    text = content_bytes.decode('latin-1')
    if '90000010' not in text:
        return None, "Not an RBC QFX file"
    text = text.replace('SECURITY:TYPE1', 'SECURITY:NONE')
    text = re.sub(r'(\d{14})\[-?\d+\]', r'\1', text)

    def replace_fitid(match):
        full_txn = match.group(0)
        date_m = re.search(r'<DTPOSTED>(\d{8})', full_txn)
        amt_m  = re.search(r'<TRNAMT>([\d.\-]+)', full_txn)
        name_m = re.search(r'<NAME>(.*?)(?=<|\n)', full_txn)
        date_s = date_m.group(1) if date_m else '00000000'
        amt_s  = amt_m.group(1)  if amt_m  else '0'
        name_s = name_m.group(1).strip() if name_m else ''
        key   = f"{date_s}|{amt_s}|{normalize_desc(name_s)[:40]}"
        fitid = hashlib.md5(key.encode()).hexdigest()[:16].upper()
        return re.sub(r'<FITID>.*?(?=<|\n)', f'<FITID>{fitid}', full_txn)

    fixed = re.sub(r'<STMTTRN>.*?</STMTTRN>', replace_fitid, text, flags=re.DOTALL)
    count = len(re.findall(r'<STMTTRN>', fixed))
    return fixed.encode('utf-8'), f"{count} transactions re-stamped with stable IDs"


# ── UI ────────────────────────────────────────────────────────────────────────

currency        = "USD"
wise_use_source = True

st.markdown("""
<div class="mg-header">
    <div class="mg-logo-text">MoneyGrit.</div>
    <div class="mg-tool-title">Bank Statement Converter</div>
</div>
""", unsafe_allow_html=True)

st.markdown("Upload your bank CSV or Excel export to convert it to QFX format for import into MoneyGrit.")
st.markdown("---")

uploaded = st.file_uploader(
    "Upload a CSV/Excel file, an RBC QFX file, or a Credit One PDF statement",
    type=['csv', 'CSV', 'xls', 'xlsx', 'qfx', 'QFX', 'pdf', 'PDF'],
    accept_multiple_files=False
)

if uploaded:
    content_bytes = uploaded.read()

    if uploaded.name.lower().endswith('.qfx'):
        fixed_bytes, msg = repair_rbc_qfx(content_bytes)
        if fixed_bytes is None:
            st.error(f"⚠ {msg}")
        else:
            st.markdown(
                f'<div class="result-row"><span><span class="format-badge">RBC QFX</span>{uploaded.name}</span>'
                f'<span class="txn-count">{msg}</span></div>',
                unsafe_allow_html=True)
            out_name = os.path.splitext(uploaded.name)[0] + "_fixed.qfx"
            st.download_button(
                label=f"⬇  Download {out_name}",
                data=fixed_bytes,
                file_name=out_name,
                mime='application/x-ofx'
            )
    elif uploaded.name.lower().endswith('.pdf'):
        try:
            pdf_text = pdf_to_text(content_bytes)
        except Exception:
            pdf_text = ''
        if not pdf_text.strip():
            st.error(
                f"⚠ We couldn't read any text in {uploaded.name}. If it's a scanned or "
                f"photographed statement, please download the statement directly from "
                f"your bank's website, or use a CSV download instead."
            )
        else:
            match = next(((key, fn) for marker, key, fn in PDF_PARSERS
                          if marker in pdf_text.upper()), None)
            if not match:
                st.error(
                    f"⚠ We can't read PDF statements from this bank yet ({uploaded.name}). "
                    f"Please download a CSV from your bank instead, or email "
                    f"support@moneygrit.com and tell us which bank it's from."
                )
            else:
                fmt, parser = match
                label, _ = FORMAT_LABELS.get(fmt, ('PDF', 'unknown'))
                try:
                    txns, check = parser(pdf_text)
                    if not txns:
                        st.error(f"⚠ No transactions found in {uploaded.name}.")
                    else:
                        st.markdown(
                            f'<div class="result-row"><span><span class="format-badge">{label}</span>{uploaded.name}</span>'
                            f'<span class="txn-count">{len(txns)} transactions found</span></div>',
                            unsafe_allow_html=True)
                        if check:
                            expected, found = check
                            if abs(expected - found) < 0.005:
                                st.success("✓ Transactions match the statement's starting and ending balances.")
                            else:
                                st.warning(
                                    f"⚠ The transactions found don't add up to the statement's balance change "
                                    f"(expected {expected:+.2f}, found {found:+.2f}). Some lines may have been "
                                    f"missed. Please check the preview before importing, or email "
                                    f"support@moneygrit.com."
                                )
                        with st.expander("Preview transactions", expanded=False):
                            preview_df = pd.DataFrame([{
                                'Date':        t['date'].strftime('%Y-%m-%d'),
                                'Description': t['description'],
                                'Amount':      f"{t['amount']:+.2f}",
                            } for t in sorted(txns, key=lambda x: x['date'], reverse=True)[:50]])
                            st.dataframe(preview_df, use_container_width=True, hide_index=True)
                        qfx_content = build_qfx(txns, account_id="IMPORT", currency=currency)
                        out_name = os.path.splitext(uploaded.name)[0] + ".qfx"
                        st.download_button(
                            label=f"⬇  Download {out_name}",
                            data=qfx_content.encode('utf-8'),
                            file_name=out_name,
                            mime='application/x-ofx'
                        )
                except Exception as e:
                    st.error(f"Error converting {uploaded.name}: {e}")
    else:
        fmt, text = detect_format(uploaded.name, content_bytes)
        label, badge_cls = FORMAT_LABELS.get(fmt, ('Unknown', 'unknown'))

        if fmt == 'unknown':
            st.error(f"⚠ Could not detect the format of {uploaded.name}. Please contact support@moneygrit.com.")
        elif fmt != 'wise' and fmt not in PARSERS:
            st.error(
                f"⚠ We don't support this bank's file layout yet ({uploaded.name}). "
                f"Please email support@moneygrit.com, tell us which bank it's from, "
                f"and we'll add it."
            )
        else:
            try:
                txns = parse_wise(text, uploaded.name, use_source_amount=wise_use_source) \
                       if fmt == 'wise' else PARSERS[fmt](text, uploaded.name)

                if not txns:
                    st.error(f"⚠ No transactions found in {uploaded.name}.")
                else:
                    st.markdown(
                        f'<div class="result-row"><span><span class="format-badge">{label}</span>{uploaded.name}</span>'
                        f'<span class="txn-count">{len(txns)} transactions found</span></div>',
                        unsafe_allow_html=True)
                    st.markdown("")

                    with st.expander("Preview transactions", expanded=False):
                        preview_df = pd.DataFrame([{
                            'Date':        t['date'].strftime('%Y-%m-%d'),
                            'Description': t['description'],
                            'Amount':      f"{t['amount']:+.2f}",
                        } for t in sorted(txns, key=lambda x: x['date'], reverse=True)[:50]])
                        st.dataframe(preview_df, use_container_width=True, hide_index=True)

                    qfx_content = build_qfx(txns, account_id="IMPORT", currency=currency)
                    out_name = os.path.splitext(uploaded.name)[0] + ".qfx"
                    st.download_button(
                        label=f"⬇  Download {out_name}",
                        data=qfx_content.encode('utf-8'),
                        file_name=out_name,
                        mime='application/x-ofx'
                    )

            except Exception as e:
                st.error(f"Error converting {uploaded.name}: {e}")

st.markdown("""
<div class="mg-footer">
    <a href="https://moneygrit.com">MoneyGrit.</a> &nbsp;·&nbsp;
    Questions? <a href="mailto:support@moneygrit.com">support@moneygrit.com</a>
</div>
""", unsafe_allow_html=True)
