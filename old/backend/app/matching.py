"""Автосверка платежей со счетами.

Правила простые и проверяемые, потому что речь о деньгах. Платёж привязывается к счёту, если:
1. в назначении платежа указан номер счёта («по счёту № 123», «сч.123») и совпала сумма остатка
   или контрагент; либо
2. номера нет, но совпали и контрагент, и сумма остатка, и такой счёт ровно один.
Если подходят несколько счетов или ни один, платёж остаётся без привязки для ручной проверки.
"""
import re
from decimal import Decimal

from .doc_models import Document

TOLERANCE = Decimal("0.01")


def number_in_purpose(number: str, purpose: str) -> bool:
    """Номер счёта должен стоять после «№», «#», «счёт», «сч.», иначе «10» совпало бы с датой 01.10.2026."""
    number = (number or "").strip()
    if not number:
        return False
    pattern = rf"(?:№|#|\bN\b|сч[её]т[а-я]*|сч\.?)\s*{re.escape(number)}(?![\w])"
    return re.search(pattern, purpose or "", re.IGNORECASE) is not None


def pick_invoice(
    amount: Decimal,
    counterparty_id: int | None,
    purpose: str,
    invoices: list[Document],
    paid: dict[int, Decimal],
) -> Document | None:
    scored = []
    for doc in invoices:
        if doc.amount is None:
            continue
        remaining = doc.amount - paid.get(doc.id, Decimal(0))
        if remaining <= 0 or amount > remaining + TOLERANCE:
            continue
        has_number = number_in_purpose(doc.number, purpose)
        same_party = counterparty_id is not None and doc.counterparty_id == counterparty_id
        same_amount = abs(remaining - amount) <= TOLERANCE
        scored.append((doc, has_number, same_party, same_amount))

    strong = [s for s in scored if s[1] and (s[2] or s[3])]
    if len(strong) == 1:
        return strong[0][0]
    if len(strong) > 1:
        exact = [s for s in strong if s[3]]
        return exact[0][0] if len(exact) == 1 else None

    weak = [s for s in scored if s[2] and s[3]]
    return weak[0][0] if len(weak) == 1 else None
