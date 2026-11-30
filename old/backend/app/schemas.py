from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    org_name: str = Field(min_length=1, max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: int
    email: str
    name: str
    role: str
    organization_id: int
    plan: str
    can: list[str] = []


ProjectStatus = Literal["planning", "in_progress", "done", "warranty", "archived"]


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    address: str = Field(default="", max_length=300)
    status: ProjectStatus = "planning"
    start_date: date | None = None
    end_date: date | None = None
    contract_value: float = Field(default=0, ge=0, le=100_000_000_000)
    manager_id: int | None = None
    foreman_id: int | None = None


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    address: str | None = Field(default=None, max_length=300)
    status: ProjectStatus | None = None
    start_date: date | None = None
    end_date: date | None = None
    contract_value: float | None = Field(default=None, ge=0, le=100_000_000_000)
    manager_id: int | None = None
    foreman_id: int | None = None


class ProjectOut(ProjectIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    is_demo: bool = False


CounterpartyKind = Literal["contractor", "supplier", "customer"]


class CounterpartyIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: CounterpartyKind = "supplier"
    inn: str = Field(default="", max_length=20)
    phone: str = Field(default="", max_length=50)
    email: str = Field(default="", max_length=200)


class CounterpartyOut(CounterpartyIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
