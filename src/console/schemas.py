# -*- coding: utf-8 -*-
"""控制台请求体的 Pydantic 模型（按模块逐步收口；旧接口的字典校验保留兼容）。"""
from __future__ import annotations

from pydantic import BaseModel, Field


class UsagePriceItem(BaseModel):
    per_million: float = Field(ge=0, le=1_000_000)


class UsagePricesBody(BaseModel):
    currency: str = Field(default="CNY", max_length=8)
    models: dict[str, UsagePriceItem] = Field(default_factory=dict)
    daily_budget: float = Field(default=0, ge=0, le=1_000_000_000)
    monthly_budget: float = Field(default=0, ge=0, le=1_000_000_000)
