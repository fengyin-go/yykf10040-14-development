"""断电挂牌/摘牌许可台账服务。

摘牌申请与许可的判定全部委托批次派单领域服务，保证「同箱同挂牌组两项均复核通过」
这一硬条件只有一处实现；通用动作接口 ``/api/power_tag/{id}/actions`` 同样走该入口。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.dispatch import dispatch_service


class PowerTagService(BaseModuleService):
    MODULE = "power_tag"
    ENTITY = "断电挂牌"
    LIST_FIELDS = [
        "挂牌编号", "保护对象", "箱号", "挂牌组", "挂牌日期", "挂牌人",
        "挂牌原因", "当前状态", "可摘牌范围", "许可编号", "摘牌时间", "许可人", "附注",
    ]
    REQUIRED_FIELDS = ["挂牌编号", "保护对象", "挂牌组"]
    STATUS_ORDER = ["挂牌中", "申请摘牌", "已摘牌", "已恢复用电"]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []

    TAG_ACTIONS = {"申请摘牌", "批准摘牌", "摘除挂牌", "摘牌", "许可恢复用电"}

    def run_action(
        self, entry_id: int, action: str, payload: Any | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action in self.TAG_ACTIONS:
            return dispatch_service.handle_tag_action(entry_id, action, payload)
        return super().run_action(entry_id, action, payload)
