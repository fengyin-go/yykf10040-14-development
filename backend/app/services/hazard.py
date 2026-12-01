"""安全检查隐患项服务：一轮安全检查下的多条隐患，供批次派单多选。

隐患项的状态由批次派单领域服务在接单、整改、复核时同步，本服务只提供台账查询
与通用登记能力，业务流转统一收口在 ``app.services.dispatch``。
"""
from __future__ import annotations

from app.services.base import BaseModuleService


class HazardService(BaseModuleService):
    MODULE = "safety_hazard"
    ENTITY = "安全隐患项"
    LIST_FIELDS = [
        "隐患编号", "所属检查", "检查日期", "检查部位", "隐患描述",
        "保护对象", "箱号", "挂牌组", "整改期限", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["隐患编号", "所属检查", "隐患描述"]
    STATUS_ORDER = ["待派单", "已派单", "整改中", "待复核", "复核通过", "复核不通过"]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []
