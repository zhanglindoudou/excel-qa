# docker/backend/app/logging_config.py
"""统一日志配置：LOG_LEVEL 环境变量切换 debug/info/error，输出到 stdout 供 docker logs 采集。

用法：
    from app.logging_config import get_logger
    logger = get_logger(__name__)

级别映射：
    debug -> DEBUG（全量：子进程命令/校验输出/修正轮次）
    info  -> INFO（阶段流转/成功失败/关键参数，默认）
    error -> ERROR（仅错误与异常）
"""
import logging
import os
import sys

_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "error": logging.ERROR,
}


def _configure():
    level_name = os.getenv("LOG_LEVEL", "info").strip().lower()
    level = _LEVELS.get(level_name, logging.INFO)
    if level_name not in _LEVELS:
        print(f"[logging] 未知 LOG_LEVEL={level_name!r}，使用 info", file=sys.stderr)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)
    # uvicorn 的 access log 级别跟随 root；error 模式下降噪
    logging.getLogger("uvicorn.access").setLevel(level if level <= logging.INFO else logging.WARNING)
    logging.getLogger("uvicorn.error").setLevel(level)
    print(f"[logging] LOG_LEVEL={level_name} -> {logging.getLevelName(level)}", file=sys.stderr)


def get_logger(name: str) -> logging.Logger:
    """获取带模块名的 logger（首次调用时完成全局配置）。"""
    if not logging.getLogger().handlers:
        _configure()
    return logging.getLogger(name)


# 模块导入即初始化（与 settings 同生命周期）
_configure()
