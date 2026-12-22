"""Exceptions shared by the CLI, clients, and write pipeline."""

from __future__ import annotations


class DailyDJError(Exception):
    """可预期的业务错误：只输出清晰提示，不打印 traceback。"""


class ConfigError(DailyDJError):
    pass


class AppleMusicError(DailyDJError):
    pass


class AppleAuthExpiredError(AppleMusicError):
    pass


class AppleWriteError(AppleMusicError):
    """Apple 写请求失败，并标明服务端是否可能已经生效（用于决定能否安全重发）。"""

    def __init__(
        self,
        message: str,
        *,
        may_have_written: bool,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.may_have_written = may_have_written
        self.status_code = status_code


class LLMError(DailyDJError):
    pass


class PlanApplyError(DailyDJError):
    """更新计划执行中断：恢复记录保持 pending，等待同日/后续安全续跑。"""
