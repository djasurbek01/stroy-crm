from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

# Текст без пробелов по краям; строка из одних пробелов не проходит.
def _text(max_length: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length)]


Name100 = _text(100)
Title300 = _text(300)
Note2000 = _text(2000)

StageKind = Literal["open", "won", "lost"]
Action = Literal["create_project", "create_tasks", "notify"]


class AutomationIn(BaseModel):
    action: Action
    params: dict = Field(default_factory=dict)

    @field_validator("params")
    @classmethod
    def _check(cls, value, info):
        action = info.data.get("action")
        if action == "create_tasks":
            tasks = value.get("tasks")
            if not isinstance(tasks, list) or not tasks or len(tasks) > 20:
                raise ValueError("tasks: нужен список от 1 до 20 задач")
            clean = []
            for item in tasks:
                title = str(item.get("title", "")).strip()[:300]
                assignee = item.get("assignee", "responsible")
                days = item.get("days", 0)
                if not title:
                    raise ValueError("у задачи нет названия")
                if assignee not in ("responsible", "owner") and not isinstance(assignee, int):
                    raise ValueError("assignee: responsible, owner или id сотрудника")
                if not isinstance(days, int) or not 0 <= days <= 365:
                    raise ValueError("days: целое от 0 до 365")
                clean.append({"title": title, "assignee": assignee, "days": days})
            return {"tasks": clean}
        if action == "notify":
            text = str(value.get("text", "")).strip()[:500]
            if not text:
                raise ValueError("text: нужен текст уведомления")
            return {"text": text}
        return {}


class AutomationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    action: str
    params: dict


class StageOut(BaseModel):
    id: int
    name: str
    position: int
    kind: str
    automations: list[AutomationOut] = []


class PipelineOut(BaseModel):
    id: int
    name: str
    position: int
    stages: list[StageOut]


class PipelineIn(BaseModel):
    name: Name100


class StageIn(BaseModel):
    name: Name100
    kind: StageKind = "open"


class StagePatch(BaseModel):
    name: Name100 | None = None
    kind: StageKind | None = None


class StageOrder(BaseModel):
    ids: list[int]


class DealIn(BaseModel):
    pipeline_id: int
    stage_id: int | None = None
    title: Title300
    counterparty_id: int | None = None
    customer_name: str | None = Field(default=None, max_length=200)
    customer_phone: str | None = Field(default=None, max_length=50)
    amount: float = Field(default=0, ge=0)
    responsible_id: int | None = None
    due_date: date | None = None
    address: str = Field(default="", max_length=300)


class DealPatch(BaseModel):
    title: Title300 | None = None
    counterparty_id: int | None = None
    amount: float | None = Field(default=None, ge=0)
    responsible_id: int | None = None
    due_date: date | None = None
    address: str | None = Field(default=None, max_length=300)


class DealOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    pipeline_id: int
    stage_id: int
    title: str
    counterparty_id: int | None
    amount: float
    responsible_id: int | None
    due_date: date | None
    address: str
    project_id: int | None
    is_demo: bool
    unsorted: bool = False
    source: str = "manual"
    state: str = "open"
    created_at: datetime


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    user_id: int | None
    kind: str
    text: str
    created_at: datetime


class TodoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    assignee_id: int | None
    due_date: date | None
    done: bool
    deal_id: int | None
    project_id: int | None
    overdue: bool


class ItemIn(BaseModel):
    title: _text(300)
    quantity: float = Field(default=1, gt=0, le=1_000_000_000)
    unit: str = Field(default="", max_length=30)
    price: float = Field(default=0, ge=0, le=1_000_000_000_000)


class ItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    title: str
    quantity: float
    unit: str
    price: float
    total: float = 0


class OfferIn(BaseModel):
    items: list[ItemIn] = Field(max_length=200)
    note: str = Field(default="", max_length=3000)
    valid_until: date | None = None


class DealDetail(DealOut):
    events: list[EventOut]
    todos: list[TodoOut]
    items: list[ItemOut] = []
    offer_note: str = ""
    offer_valid_until: date | None = None
    offer_shared: bool = False
    offer_accepted_at: datetime | None = None


class MoveIn(BaseModel):
    stage_id: int


class NoteIn(BaseModel):
    text: Note2000


class TodoIn(BaseModel):
    title: Title300
    assignee_id: int | None = None
    due_date: date | None = None
    deal_id: int | None = None
    project_id: int | None = None


class TodoPatch(BaseModel):
    title: Title300 | None = None
    assignee_id: int | None = None
    due_date: date | None = None
    done: bool | None = None
