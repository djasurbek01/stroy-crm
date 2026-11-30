"""Разбор банковской выписки: формат 1CClientBankExchange, Excel и CSV.

Банки выгружают немного по-разному, поэтому разбор терпимый: разные названия полей, несколько счетов,
назначение платежа, разбитое на строки, шапка таблицы не в первой строке, разные знаки минуса.
Строки, которые не удалось прочитать, не теряются молча: они возвращаются счётчиком skipped.
"""
import csv
import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException
from openpyxl import load_workbook

# Названия колонок в таблицах. Сравнение по началу слова, чтобы «Сумма (руб.)» тоже подошло.
ALIASES = {
    "date": ("дата платежа", "дата операции", "дата проводки", "дата списания", "дата"),
    "amount": ("сумма операции", "сумма платежа", "сумма"),
    "income": ("приход", "поступление", "кредит", "зачисление"),
    "expense": ("расход", "списание", "дебет"),
    "inn": ("инн контрагента", "инн получателя", "инн плательщика", "инн"),
    "party": ("контрагент", "получатель", "плательщик", "наименование контрагента", "наименование"),
    "purpose": ("назначение платежа", "назначение", "описание", "комментарий"),
    "number": ("номер документа", "номер", "№"),
}
MINUSES = "−–—‒﹣－"


def decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise HTTPException(status_code=422, detail="bad_statement_file")


def parse_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y", "%Y%m%d", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_amount(value) -> Decimal | None:
    """Принимает 1234.5, «1 234,50», «-100», «−100» (длинный минус), «100 р.»."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip()
    for minus in MINUSES:
        text = text.replace(minus, "-")
    text = re.sub(r"[^\d,.\-]", "", text)  # пробелы (в том числе неразрывные), «р.», «₽»
    if text.count(",") and text.count("."):
        text = text.replace(",", "")  # 1,234.50
    else:
        text = text.replace(",", ".")
    if text in ("", "-", ".", "-."):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def parse_1c(text: str) -> tuple[str, list[dict], int]:
    """Возвращает (наш расчётный счёт или счета через запятую, платежи, число пропущенных документов)."""
    lines = [line.strip() for line in text.lstrip("﻿").splitlines()]
    first = next((line for line in lines if line), "")
    if not first.startswith("1CClientBankExchange"):
        raise HTTPException(status_code=422, detail="not_1c_statement")

    accounts: list[str] = []
    documents: list[dict] = []
    current: dict | None = None
    for line in lines:
        if line.startswith("СекцияДокумент"):
            current = {}
        elif line == "КонецДокумента":
            if current is not None:
                documents.append(current)
            current = None
        elif "=" in line:
            key, value = line.split("=", 1)
            key = key.strip()
            if current is not None:
                current[key] = value.strip()
            elif key == "РасчСчет" and value.strip() and value.strip() not in accounts:
                accounts.append(value.strip())

    def field(doc, *names):
        for name in names:
            if doc.get(name):
                return doc[name]
        return ""

    rows: list[dict] = []
    skipped = 0
    for doc in documents:
        payer_account = field(doc, "ПлательщикСчет", "ПлательщикРасчСчет")
        if accounts:
            outgoing = payer_account in accounts
        else:
            outgoing = bool(doc.get("ДатаСписано"))
        if outgoing:
            when = parse_date(field(doc, "ДатаСписано", "Дата"))
            name = field(doc, "Получатель1", "Получатель")
            inn = field(doc, "ПолучательИНН")
        else:
            when = parse_date(field(doc, "ДатаПоступило", "Дата"))
            name = field(doc, "Плательщик1", "Плательщик")
            inn = field(doc, "ПлательщикИНН")
        amount = parse_amount(doc.get("Сумма"))
        if when is None or amount is None or amount <= 0:
            skipped += 1
            continue
        purpose = " ".join(
            doc[key] for key in sorted(doc) if key.startswith("НазначениеПлатежа") and doc[key]
        )
        rows.append(
            {
                "pay_date": when,
                "amount": amount,
                "direction": "out" if outgoing else "in",
                "purpose": purpose[:2000],
                "party_name": name[:300],
                "party_inn": re.sub(r"\D", "", inn)[:20],
                "doc_number": doc.get("Номер", "")[:50],
            }
        )
    return ", ".join(accounts), rows, skipped


def _normalize(header) -> str:
    text = str(header or "").lower().replace("ё", "е")
    text = re.sub(r"\(.*?\)", "", text)
    return re.sub(r"\s+", " ", text).strip(" .:")


def _match_columns(row) -> dict[str, int]:
    columns: dict[str, int] = {}
    for index, cell in enumerate(row):
        text = _normalize(cell)
        if not text:
            continue
        for key, names in ALIASES.items():
            if key in columns:
                continue
            if any(text == name or (len(name) > 3 and text.startswith(name)) for name in names):
                columns[key] = index
                break
    return columns


def _has_needed(columns: dict) -> bool:
    return "date" in columns and ("amount" in columns or "income" in columns or "expense" in columns)


def _parse_table(table: list) -> tuple[str, list[dict], int]:
    """Общий разбор таблицы (Excel и CSV). Шапку ищем в первых 20 строках: в выписках бывает преамбула."""
    table = [list(r) for r in table]
    header_at = None
    columns: dict[str, int] = {}
    for index, row in enumerate(table[:20]):
        found = _match_columns(row)
        if _has_needed(found):
            header_at, columns = index, found
            break
    if header_at is None:
        raise HTTPException(status_code=422, detail="no_payment_columns")

    def cell(row, key):
        i = columns.get(key)
        return row[i] if i is not None and i < len(row) else None

    rows: list[dict] = []
    skipped = 0
    for row in table[header_at + 1 :]:
        if all(c in (None, "") for c in row):
            continue
        when = parse_date(cell(row, "date"))
        income = parse_amount(cell(row, "income"))
        expense = parse_amount(cell(row, "expense"))
        signed = parse_amount(cell(row, "amount"))
        if income and income > 0:
            amount, direction = income, "in"
        elif expense and expense > 0:
            amount, direction = expense, "out"
        elif signed is not None and signed != 0:
            amount, direction = abs(signed), "out" if signed < 0 else "in"
        else:
            amount, direction = None, "out"
        if when is None or amount is None:
            skipped += 1
            continue
        rows.append(
            {
                "pay_date": when,
                "amount": amount,
                "direction": direction,
                "purpose": str(cell(row, "purpose") or "")[:2000],
                "party_name": str(cell(row, "party") or "")[:300],
                "party_inn": re.sub(r"\D", "", str(cell(row, "inn") or ""))[:20],
                "doc_number": str(cell(row, "number") or "")[:50],
            }
        )
    return "", rows, skipped


def parse_xlsx(data: bytes) -> tuple[str, list[dict], int]:
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise HTTPException(status_code=422, detail="bad_statement_file")
    table = list(workbook.worksheets[0].iter_rows(values_only=True))
    if not table:
        raise HTTPException(status_code=422, detail="empty_excel_file")
    return _parse_table(table)


def parse_csv(text: str) -> tuple[str, list[dict], int]:
    sample = "\n".join(text.splitlines()[:20])
    delimiter = max(";\t,", key=sample.count)
    if sample.count(delimiter) == 0:
        raise HTTPException(status_code=422, detail="bad_statement_file")
    table = list(csv.reader(io.StringIO(text.lstrip("﻿")), delimiter=delimiter))
    if not table:
        raise HTTPException(status_code=422, detail="empty_excel_file")
    return _parse_table(table)
