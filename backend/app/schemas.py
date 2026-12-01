"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 批次派单生命周期动作的可选业务参数（通用动作接口与专用派单接口共用一套语义）。
    team: str | None = None
    result: str | None = None
    reviewer: str | None = None
    operator: str | None = None
    shift: str | None = None
    note: str | None = None
    at: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)
