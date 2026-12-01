"""检查批次派单专用接口：批次派发/重送、逐条接单/整改/复核/改派/结清、摘牌申请与许可。

路由层只做契约转换，所有业务规则在 ``app.services.dispatch`` 中实现。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.dispatch import dispatch_service

router = APIRouter(prefix="/api/dispatch", tags=["检查批次派单"])


class BatchItemIn(BaseModel):
    hazard_code: str
    team: str | None = None
    due_date: str | None = None
    note: str | None = None


class BatchDispatchIn(BaseModel):
    batch_no: str | None = None
    safety_ref: str | int | None = None
    round_code: str | None = None
    hazard_codes: list[str] = Field(default_factory=list)
    items: list[BatchItemIn] = Field(default_factory=list)
    dispatcher: str | None = None
    due_date: str | None = None
    remark: str | None = None
    at: str | None = None


class OrderActionIn(BaseModel):
    team: str | None = None
    result: str | None = None
    reviewer: str | None = None
    operator: str | None = None
    accepter: str | None = None
    requester: str | None = None
    shift: str | None = None
    note: str | None = None
    remark: str | None = None
    at: str | None = None
    permit_no: str | None = None


class TagRequestIn(BaseModel):
    operator: str | None = None
    requester: str | None = None
    shift: str | None = None
    note: str | None = None
    at: str | None = None
    permit_no: str | None = None


@router.get("/rounds")
def list_rounds() -> dict[str, Any]:
    """一轮安全检查及其隐患、逐项整改状态与挂牌放行范围（派单多选页数据源）。"""
    return {"ok": True, "rounds": dispatch_service.rounds_view()}


@router.get("/hazards")
def list_hazards() -> dict[str, Any]:
    """安全隐患项台账（含每张隐患单的最新状态）。"""
    return {"ok": True, "items": dispatch_service.hazards_view()}


@router.get("/batches")
def list_batches() -> dict[str, Any]:
    """整改派单批次列表（含逐条订单视图与摘牌闸门）。"""
    views = dispatch_service.list_batch_views()
    return {"ok": True, "items": views, "total": len(views)}


@router.post("/batches")
def create_or_resubmit_batch(payload: BatchDispatchIn) -> dict[str, Any]:
    """批量派发；携带相同 batch_no 重复提交即「重送原批」：保留成功项原编号/班组，补发缺失项。"""
    return dispatch_service.create_or_resubmit(payload.model_dump())


@router.post("/batches/{batch_no}/resubmit")
def resubmit_batch(batch_no: str, payload: BatchDispatchIn | None = None) -> dict[str, Any]:
    """按批次原始隐患清单重送原批（也可在请求体中覆盖批次号之外的字段）。"""
    data = payload.model_dump() if payload is not None else {}
    return dispatch_service.resubmit_batch(batch_no, data)


@router.get("/batches/{batch_no}")
def get_batch(batch_no: str) -> dict[str, Any]:
    view = dispatch_service.batch_view(batch_no)
    if view is None:
        return {"ok": False, "message": f"整改派单批次 {batch_no} 不存在"}
    return {"ok": True, **view}


@router.post("/batches/{batch_no}/tag-request")
def request_tag(batch_no: str, payload: TagRequestIn | None = None) -> dict[str, Any]:
    """从原批次提出摘牌申请；条件不满足时返回 ok=False 与逐项阻塞原因。"""
    return dispatch_service.request_tag_release(
        batch_no, payload.model_dump() if payload is not None else {}
    )


@router.post("/batches/{batch_no}/tag-release")
def release_tag(batch_no: str, payload: TagRequestIn | None = None) -> dict[str, Any]:
    """安全员核对两项均通过后，发出摘牌、恢复用电许可（硬闸门在领域服务内）。"""
    return dispatch_service.release_tag(
        batch_no, payload.model_dump() if payload is not None else {}
    )


@router.post("/orders/{order_id}/accept")
def accept_order(order_id: int, payload: OrderActionIn) -> dict[str, Any]:
    """班组按条接单；改派指定班组后，非指定班组接单会被拒绝。"""
    return dispatch_service.accept_order(order_id, payload.model_dump())


@router.post("/orders/{order_id}/complete")
def complete_order(order_id: int, payload: OrderActionIn) -> dict[str, Any]:
    """责任班组完成整改并送复核。"""
    return dispatch_service.complete_order(order_id, payload.model_dump())


@router.post("/orders/{order_id}/review")
def review_order(order_id: int, payload: OrderActionIn) -> dict[str, Any]:
    """安全员逐条记录复核结论（通过/不通过），并同步安全检查与摘牌范围。"""
    return dispatch_service.review_order(order_id, payload.model_dump())


@router.post("/orders/{order_id}/settle")
def settle_order(order_id: int, payload: OrderActionIn) -> dict[str, Any]:
    """复核通过后该条整改单可由责任班组结清（不影响同箱其他项的摘牌条件）。"""
    return dispatch_service.settle_order(order_id, payload.model_dump())


@router.post("/orders/{order_id}/reassign")
def reassign_order(order_id: int, payload: OrderActionIn) -> dict[str, Any]:
    """把尚未领取的条目改派给新班组；已接单条目拒绝改派、原单不重开。"""
    return dispatch_service.reassign_order(order_id, payload.model_dump())
