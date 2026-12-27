"""PanHunt 搜索渠道自描述规范与表单声明。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .client import PanHuntClient
from .provider import create_panhunt_provider
from .service import PanHuntSearchService
from ...core.definitions import FieldSpec, GroupSpec, SearchSourceDefinition


class PanHuntSourceDefinition(SearchSourceDefinition):
    """PanHunt 搜索渠道规范（免登录聚合，只取 115）。"""

    id = "panhunt"
    name = "PanHunt"
    icon = "mdi-radar"
    color = "orange-darken-2"
    order = 47

    @classmethod
    def create_client(cls, config: Dict[str, Any], context: Optional[Any] = None) -> Any:
        if not bool(cls.config_value(config, "panhunt_enabled", True)):
            return None
        return PanHuntClient(
            base_url=str(
                cls.config_value(config, "panhunt_base_url", PanHuntClient.DEFAULT_BASE_URL)
                or PanHuntClient.DEFAULT_BASE_URL
            ),
            proxy=(context or {}).get("proxy"),
            timeout=int(cls.config_value(config, "panhunt_timeout", 30) or 30),
            request_interval=float(
                cls.config_value(config, "panhunt_request_interval", 3.5) or 3.5
            ),
        )

    @classmethod
    def get_config_groups(cls, context: Optional[Dict[str, Any]] = None) -> List[GroupSpec]:
        return [
            GroupSpec(
                tab="panhunt",
                title="PanHunt",
                icon="mdi-radar",
                hint="聚合 60+ 资源源的免登录搜索，只取 115 结果参与转存与洗版。",
                fields=[
                    FieldSpec(
                        key="panhunt_enabled",
                        label="启用 PanHunt",
                        type="switch",
                        default=True,
                        cols=4,
                    ),
                    FieldSpec(
                        key="panhunt_base_url",
                        label="服务地址",
                        placeholder=PanHuntClient.DEFAULT_BASE_URL,
                        default=PanHuntClient.DEFAULT_BASE_URL,
                        cols=8,
                    ),
                    FieldSpec(
                        key="test_panhunt",
                        label="测试搜索",
                        type="test-source",
                        source="panhunt",
                        cols=12,
                    ),
                ],
            ),
            GroupSpec(
                tab="panhunt",
                title="搜索与风控",
                icon="mdi-shield-search",
                hint="站点限流一分钟 20 次；请求间隔不低于 3.5 秒且每分钟最多 15 次。",
                fields=[
                    FieldSpec(
                        key="panhunt_result_limit",
                        label="候选上限",
                        type="number",
                        default=20,
                        min=1,
                        max=80,
                        cols=4,
                    ),
                    FieldSpec(
                        key="panhunt_request_interval",
                        label="请求间隔",
                        type="number",
                        default=3.5,
                        min=3.5,
                        max=10,
                        step=0.5,
                        suffix="秒",
                        cols=4,
                    ),
                    FieldSpec(
                        key="panhunt_timeout",
                        label="搜索超时",
                        type="number",
                        default=30,
                        min=5,
                        max=120,
                        suffix="秒",
                        cols=4,
                    ),
                ],
            ),
        ]

    @classmethod
    def create_provider(
            cls, service: Any, client: Any, config: Dict[str, Any], context: Optional[Any] = None
    ) -> Any:
        if not client:
            return None
        limit = int(cls.config_value(config, "panhunt_result_limit", 20) or 20)
        return create_panhunt_provider(
            PanHuntSearchService(client, limit),
            {"result_limit": limit},
        )
