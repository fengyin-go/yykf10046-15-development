"""业务路由汇总：成对对照路由固定路径，先于通用资源路由注册。"""
from __future__ import annotations

from app.routers import pair, resource

ROUTERS = [pair, resource]
