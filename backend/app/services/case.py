"""案例登记领域服务：为登记案例补齐稳定的案例登记编号，供成对对照引用。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class CaseService(BaseModuleService):
    MODULE = "case"
    ENTITY = "案例"
    OPERATION_TERM = "登记案例"
    ACTION_HOLD = None
    LIST_FIELDS = ["案例描述", "收集渠道", "收件日期", "紧急程度", "登记编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["案例描述", "收集渠道", "收件日期"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记案例": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super()._create_entry(values)
        if entry is not None and not str(entry.get("登记编号") or "").strip():
            entry["登记编号"] = f"CASE-{entry['id']:04d}"
        return entry, missing
