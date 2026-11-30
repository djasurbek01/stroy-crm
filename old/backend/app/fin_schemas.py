from datetime import date

from pydantic import BaseModel, ConfigDict


class PaymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int | None
    counterparty_id: int | None
    document_id: int | None
    match: str
    pay_date: date
    amount: float
    direction: str
    purpose: str
    party_name: str
    party_inn: str
    doc_number: str


class PaymentPatch(BaseModel):
    project_id: int | None = None
    counterparty_id: int | None = None
    document_id: int | None = None


class PaymentImportOut(BaseModel):
    account: str
    rows: int
    new: int
    duplicates: int
    matched: int
    invoices: int
    skipped: int
    created: int
    preview: list[dict]
    dry_run: bool
