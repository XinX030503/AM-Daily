"""Command-line arguments and dispatch for AM-Daily."""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

from .errors import (
    AppleMusicError,
    DailyDJError,
)
from .security import (
    logger,
    redact,
)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Apple Music AI 每日推荐：自动选歌、曲库校验并滚动维护「今日推荐」与「近7天日推」。"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--dry-run",
        action="store_true",
        help="只读试跑：执行反馈扫描、资料库新增、品味画像判断、选歌与曲库校验并打印；不修改歌单、state.json、恢复记录，也不提交",
    )
    group.add_argument(
        "--sync-state",
        action="store_true",
        help="正式流程第一步：从 STATE_BRANCH 指定的远端分支校验最新 state.json，并仅以快进方式把工作区对齐到该远端提交；失败即中止",
    )
    group.add_argument(
        "--discard-pending",
        action="store_true",
        help="放弃无法恢复的 pending_update：只修改 state.json，不访问 Apple Music；没有待恢复计划时安全跳过",
    )
    group.add_argument(
        "--recover",
        action="store_true",
        help="恢复阶段：幂等执行已持久化的 pending_update（同日或跨日）并立即落盘恢复结果；没有待恢复计划时安全跳过",
    )
    group.add_argument(
        "--prepare",
        action="store_true",
        help="准备阶段（绝不写 Apple Music）：无待恢复计划且今日未完成时，生成并持久化今天的新计划",
    )
    group.add_argument(
        "--apply",
        action="store_true",
        help="执行阶段：幂等执行今天已持久化的 pending_update 并落盘最终 state.json",
    )
    group.add_argument(
        "--write-summary",
        action="store_true",
        help="把 DAILY_DJ_SUMMARY_FILE 与 Git/运行状态渲染为 GitHub Actions 运行摘要",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="同一天已完成更新时强制重新生成并执行（默认跳过；对未完成计划无影响）",
    )
    parser.add_argument(
        "--persist-remote",
        action="store_true",
        help="与 --recover/--apply 配合：发 Apple POST 前把不确定写入意图提交并推送到 STATE_BRANCH 远端分支，确认远端 tip 后才发 POST",
    )
    return parser.parse_args(argv)


def run_cli(argv: Sequence[str] | None, api: ModuleType) -> int:
    api.configure_logging()
    api.load_dotenv(api.ENV_FILE, override=False)
    args = api.parse_args(argv)
    if args.write_summary:
        return api.write_github_step_summary()
    if args.sync_state:
        try:
            info = api.sync_state_from_remote()
            if output := os.environ.get("GITHUB_OUTPUT"):
                ready = "true" if info["schedule_ready"] else "false"
                try:
                    with Path(output).open("a", encoding="utf-8") as handle:
                        handle.write(f"schedule_ready={ready}\n")
                except OSError as exc:
                    raise DailyDJError("无法写入 GitHub Actions 的定时就绪状态") from exc
            return 0
        except DailyDJError as exc:
            logger.error("%s", redact(str(exc)))
            return 1
    if args.discard_pending:
        try:
            return api.discard_pending_update(api.STATE_FILE)
        except DailyDJError as exc:
            logger.error("%s", redact(str(exc)))
            return 1
    try:
        config = api.load_config(os.environ, dry_run=args.dry_run, force=args.force)
        api.register_config_secrets(config)
        with (
            api.load_apple_adapter(config.apple_storefront) as apple,
            api.open_llm_client(config) as llm,
        ):
            if args.dry_run:
                for name, playlist_id in (
                    ("今日推荐", config.today_playlist_id),
                    ("近7天日推", config.history_playlist_id),
                ):
                    if playlist_id:
                        try:
                            tracks = apple.get_library_playlist_tracks(playlist_id)
                        except AppleMusicError as exc:
                            raise AppleMusicError(f"「{name}」只读检查失败：{exc}") from None
                        logger.info("「%s」只读检查通过（%s 首）", name, len(tracks))
                return api.run_pipeline(config, apple, llm)
            if args.recover:
                return api.recover_pending_update(config, apple, remote_persist=args.persist_remote)
            if args.prepare:
                return api.prepare_update(config, apple, llm)
            if args.apply:
                return api.apply_pending_update(config, apple, remote_persist=args.persist_remote)
            return api.run_pipeline(config, apple, llm)
    except DailyDJError as exc:
        logger.error("%s", redact(str(exc)))
        return 1
    except KeyboardInterrupt:
        logger.error("运行已被手动取消")
        return 130
    except Exception as exc:  # noqa: BLE001 - 兜底：绝不输出可能携带敏感信息的原始异常或 traceback
        logger.error("未预期的错误：%s：%s", type(exc).__name__, redact(str(exc)))
        return 1
