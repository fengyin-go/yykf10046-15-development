"""成对对照接口：双模型成对任务的创建、回执、补算、核对与报告。

与通用资源路由分开，路径固定在 /api/pair 下，且先于资源路由注册，
避免被 /api/{module} 动态路径抢先匹配。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.pair import pair_service

router = APIRouter(prefix="/api/pair", tags=["成对对照"])


class CreateTaskPayload(BaseModel):
    task_name: str
    case_ids: list[int] = Field(min_length=1)
    left_model_id: int
    right_model_id: int
    owner: str = "质检负责人"


class ReceiptPayload(BaseModel):
    purpose: str = "对照"
    predicted_category: str
    confidence: float | str
    evidence: str = ""
    case_body: str = ""
    model_id: int | None = None


class RoutineReceiptPayload(BaseModel):
    side: str
    predicted_category: str
    confidence: float | str
    model_id: int | None = None


class RecomputePayload(BaseModel):
    side: str


def _ok(entry: dict[str, Any] | None, message: str) -> dict[str, Any]:
    return {"ok": entry is not None, "message": message, "entry": entry}


@router.get("/tasks")
def list_tasks() -> dict[str, Any]:
    return {"items": pair_service.list_tasks(), "total": len(pair_service.list_tasks())}


@router.post("/tasks")
def create_task(payload: CreateTaskPayload) -> dict[str, Any]:
    refs = [{"case_id": cid} for cid in dict.fromkeys(payload.case_ids)]
    entry, error = pair_service.create_task(
        payload.task_name.strip(),
        refs,
        payload.left_model_id,
        payload.right_model_id,
        owner=payload.owner,
    )
    if entry is None:
        raise HTTPException(status_code=400, detail=error)
    return _ok(entry, "成对对照任务已创建，两侧调用已生成")


@router.get("/tasks/{task_id}")
def get_task(task_id: int) -> dict[str, Any]:
    task = pair_service.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"成对任务 {task_id} 不存在")
    return task


@router.get("/tasks/{task_id}/items")
def list_items(task_id: int) -> dict[str, Any]:
    if pair_service.get_task(task_id) is None:
        raise HTTPException(status_code=404, detail=f"成对任务 {task_id} 不存在")
    items = pair_service.list_items(task_id)
    return {"items": items, "total": len(items)}


@router.get("/tasks/{task_id}/calls")
def list_calls(task_id: int) -> dict[str, Any]:
    calls = pair_service.list_calls(task_id)
    return {"items": calls, "total": len(calls)}


@router.get("/tasks/{task_id}/receipts")
def list_receipts(task_id: int) -> dict[str, Any]:
    receipts = pair_service.list_receipts(task_id)
    return {"items": receipts, "total": len(receipts)}


@router.get("/tasks/{task_id}/check")
def check_task(task_id: int) -> dict[str, Any]:
    snapshot = pair_service.check_task(task_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail=f"成对任务 {task_id} 不存在")
    return snapshot


@router.post("/tasks/{task_id}/write-results")
def write_results(task_id: int) -> dict[str, Any]:
    entry, message = pair_service.write_results(task_id)
    if entry is None:
        raise HTTPException(status_code=400, detail=message)
    return _ok(entry, message)


@router.post("/tasks/{task_id}/publish")
def publish_report(task_id: int) -> dict[str, Any]:
    report, error = pair_service.publish_report(task_id)
    if report is None:
        raise HTTPException(status_code=400, detail=error)
    return _ok(report, "分歧报告已发布，每条均关联两侧实际采纳的调用")


@router.get("/reports")
def list_reports() -> dict[str, Any]:
    reports = pair_service.list_reports()
    return {"items": reports, "total": len(reports)}


@router.get("/items/{item_id}")
def item_detail(item_id: int) -> dict[str, Any]:
    detail = pair_service.item_detail(item_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"已配对项 {item_id} 不存在")
    return detail


@router.post("/items/{item_id}/recompute")
def recompute(item_id: int, payload: RecomputePayload) -> dict[str, Any]:
    call, error = pair_service.recompute(item_id, payload.side.strip())
    if call is None:
        raise HTTPException(status_code=400, detail=error)
    return _ok(call, error)


@router.post("/calls/{call_id}/receipts")
def deliver_receipt(call_id: int, payload: ReceiptPayload) -> dict[str, Any]:
    receipt, message, accepted = pair_service.deliver_receipt(
        call_id,
        purpose=payload.purpose.strip(),
        predicted_category=payload.predicted_category,
        confidence=payload.confidence,
        evidence=payload.evidence,
        case_body=payload.case_body,
        model_id=payload.model_id,
    )
    if receipt is None:
        # 无法关联或重复送达：未生成任何回执记录。
        raise HTTPException(status_code=400, detail=message)
    if not accepted:
        # 回执已登记但被拒绝（迟到、正文不符），记录可查，用 422 表达业务不可采纳。
        raise HTTPException(
            status_code=422,
            detail={"message": message, "receipt_id": receipt["id"],
                    "reject_reason": receipt["reject_reason"]},
        )
    return _ok(receipt, message)


@router.post("/items/{item_id}/routine-receipts")
def deliver_routine_receipt(item_id: int, payload: RoutineReceiptPayload) -> dict[str, Any]:
    receipt, message, _accepted = pair_service.deliver_routine_receipt(
        item_id,
        payload.side.strip(),
        predicted_category=payload.predicted_category,
        confidence=payload.confidence,
        model_id=payload.model_id,
    )
    if receipt is None:
        raise HTTPException(status_code=400, detail=message)
    # 常规预测一律不进对照：记录留痕并以 422 明确不可采纳。
    raise HTTPException(
        status_code=422,
        detail={"message": message, "receipt_id": receipt["id"],
                "reject_reason": receipt["reject_reason"]},
    )
