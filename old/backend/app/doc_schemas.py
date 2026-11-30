from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    counterparty_id: int | None
    assignee_id: int | None
    contract_id: int | None
    title: str
    created_by: int | None = None
    number: str = ""
    amount: float | None = None
    paid_amount: float = 0
    pay_status: str = ""
    doc_type: str
    category: str = ""
    status: str
    due_date: date | None
    version: int
    overdue: bool
    created_at: datetime


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    version: int
    filename: str
    size: int
    uploaded_by: int
    created_at: datetime


class ApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    decision: str
    comment: str
    created_at: datetime


class DocumentDetail(DocumentOut):
    versions: list[VersionOut]
    approvals: list[ApprovalOut]


class DecisionIn(BaseModel):
    decision: Literal["approved", "rejected"]
    comment: str = Field(default="", max_length=2000)
