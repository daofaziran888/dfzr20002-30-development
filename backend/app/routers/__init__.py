"""业务路由汇总：现场签收路由、跨模块会展引擎、通用资源路由。"""
from __future__ import annotations

from app.routers.resource import router as resource_router
from app.routers.exhibition_routes import exhibition_router
from app.routers.site_signoff_routes import router as site_signoff_router

# 固定/前缀路由必须在通用 /api/{module} 动态路由之前匹配。
ROUTERS = [site_signoff_router, exhibition_router, resource_router]
