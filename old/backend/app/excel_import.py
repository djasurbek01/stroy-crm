"""Разбор Excel-таблицы закупок: русские заголовки в любом порядке колонок."""
import io
import re

from fastapi import HTTPException
from openpyxl import load_workbook

ALIASES = {
    "item": ("наименование", "материал", "позиция", "название", "товар", "что купить"),
    "quantity": ("количество", "кол-во", "колво", "кол.", "объем", "объём"),
    "unit": ("ед", "ед.", "ед. изм.", "ед.изм.", "единица", "единицы"),
    "amount": ("сумма", "стоимость", "цена", "итого"),
    "supplier": ("поставщик", "контрагент", "продавец"),
}


def parse_number(value) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = re.sub(r"[^\d,.\-]", "", str(value)).replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _match_columns(header: list) -> dict[str, int]:
    found: dict[str, int] = {}
    for index, cell in enumerate(header):
        text = str(cell or "").strip().casefold()
        for key, names in ALIASES.items():
            if key not in found and text in names:
                found[key] = index
    return found


def read_rows(data: bytes) -> tuple[dict[str, int], list[dict], int]:
    """Возвращает (найденные колонки, строки, число пропущенных пустых строк)."""
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise HTTPException(status_code=422, detail="bad_excel_file")
    sheet = workbook.worksheets[0]
    rows = list(sheet.iter_rows(values_only=True))
    if not rows:
        raise HTTPException(status_code=422, detail="empty_excel_file")
    columns = _match_columns(list(rows[0]))
    if "item" not in columns:
        raise HTTPException(status_code=422, detail="no_item_column")

    parsed = []
    skipped = 0
    for row in rows[1:]:
        def cell(key):
            index = columns.get(key)
            return row[index] if index is not None and index < len(row) else None

        item = str(cell("item") or "").strip()
        if not item:
            if any(c not in (None, "") for c in row):
                skipped += 1
            continue
        parsed.append(
            {
                "item": item[:300],
                "quantity": parse_number(cell("quantity")) or 1,
                "unit": str(cell("unit") or "").strip()[:30],
                "amount": parse_number(cell("amount")) or 0,
                "supplier": str(cell("supplier") or "").strip()[:200],
            }
        )
    return columns, parsed, skipped
