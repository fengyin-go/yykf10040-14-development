"""业务路由汇总：批次派单专用路由在前，统一资源路由按模块 key 分派到领域服务。"""
from app.routers import dispatch, resource

# 专用路由必须先于 /api/{module}/{entry_id} 注册，避免 /api/dispatch/... 被动态资源路由吞掉。
ROUTERS = [dispatch, resource]
