from typing import Optional

from pydantic import BaseModel, Field


class LoginIn(BaseModel):
    username: str
    password: str


class DishOut(BaseModel):
    code: str
    name: str
    station: str
    cook_seconds: int
    max_wait_seconds: int
    daily_total: int
    reserved: int
    consumed: int
    available: int
    price: int
    spec_options: dict


class SessionIn(BaseModel):
    physical_table_no: str = Field(min_length=1, max_length=16)


class ConfirmLineIn(BaseModel):
    dish_code: str
    spec: dict
    qty: int = Field(ge=1, le=20)
    remark: str = Field(default="", max_length=256)


class ConfirmIn(BaseModel):
    dispatch_policy: str = Field(default="batch", pattern="^(batch|immediate)$")
    lines: list[ConfirmLineIn] = Field(min_length=1)


class ModifyLineIn(BaseModel):
    qty: Optional[int] = Field(default=None, ge=1, le=20)
    remark: Optional[str] = Field(default=None, max_length=256)


class ItemIdsIn(BaseModel):
    item_ids: list[int] = Field(min_length=1)


class DisposalConfirmIn(BaseModel):
    note: str = Field(default="", max_length=256)


class AdvanceIn(BaseModel):
    seconds: int = Field(ge=1, le=7200)


# ---------------- 套餐报价 ----------------

class QuoteChoiceIn(BaseModel):
    slot_key: str
    dish_code: str
    spec: dict


class ComboQuoteIn(BaseModel):
    combo_code: str
    qty: int = Field(default=1, ge=1, le=10)
    choices: list[QuoteChoiceIn] = Field(min_length=1)


class AcceptQuoteIn(BaseModel):
    sale_mode: Optional[str] = Field(default=None, pattern="^(package|split)$")
    dispatch_policy: str = Field(default="batch", pattern="^(batch|immediate)$")


class SwapQuoteIn(BaseModel):
    slot_key: str
    to_dish_code: str
    spec: dict


class RemoveQuoteIn(BaseModel):
    slot_key: str


class DishUpdateIn(BaseModel):
    price: Optional[int] = Field(default=None, ge=0)
    daily_total: Optional[int] = Field(default=None, ge=0)


class SubstitutionUpdateIn(BaseModel):
    surcharge: int = Field(ge=0)
