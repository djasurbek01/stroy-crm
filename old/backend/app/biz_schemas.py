from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

ContractStatus = Literal["draft", "review", "signed", "closed"]
PurchaseStatus = Literal["request", "ordered", "delivered", "paid"]


class ContractIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    counterparty_id: int | None = None
    amount: float = Field(default=0, ge=0)
    status: ContractStatus = "draft"
    due_date: date | None = None


class ContractPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    counterparty_id: int | None = None
    amount: float | None = Field(default=None, ge=0)
    status: ContractStatus | None = None
    due_date: date | None = None


class ContractOut(ContractIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    project_id: int


class PurchaseIn(BaseModel):
    item: str = Field(min_length=1, max_length=300)
    quantity: float = Field(default=1, gt=0)
    unit: str = Field(default="", max_length=30)
    amount: float = Field(default=0, ge=0)
    status: PurchaseStatus = "request"
    contract_id: int | None = None
    counterparty_id: int | None = None


class PurchasePatch(BaseModel):
    item: str | None = Field(default=None, min_length=1, max_length=300)
    quantity: float | None = Field(default=None, gt=0)
    unit: str | None = Field(default=None, max_length=30)
    amount: float | None = Field(default=None, ge=0)
    status: PurchaseStatus | None = None
    contract_id: int | None = None
    counterparty_id: int | None = None


class PurchaseOut(PurchaseIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    project_id: int


class ImportResult(BaseModel):
    columns: dict[str, str]
    rows: int
    created: int
    skipped: int
    preview: list[dict]
    dry_run: bool


class TeamMemberIn(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=8, max_length=64)
    role: Literal["manager", "foreman", "buyer", "accountant", "pm", "storekeeper"] = "foreman"


class PasswordSet(BaseModel):
    password: str = Field(min_length=8, max_length=64)


class TeamMemberOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str
    name: str
    role: str


class DashboardItem(BaseModel):
    project_id: int
    name: str
    address: str
    status: str
    documents: int
    in_review: int
    overdue: int
    purchases_open: int
    contracts: int
