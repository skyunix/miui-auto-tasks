'''
Date: 2023-11-12 14:05:06
LastEditors: Night-stars-1 nujj1042633805@gmail.com
LastEditTime: 2023-11-24 17:39:16
'''
import os
import sys

from loguru import logger


class InterceptHandler:
    """拦截器"""

    message = ""
    """消息"""

    def __init__(self, record: dict):
        self.write(record)

    def write(self, record: dict):
        """写入"""
        InterceptHandler.message += f"{record.get('message')}\n"

path_log = os.path.join("logs", '日志文件.log')
log = logger
log.remove()

# stdout 默认 INFO，可通过环境变量 MIUITASK_LOG_LEVEL 或运行时 set_stdout_level 调整
STDOUT_LEVEL = os.getenv("MIUITASK_LOG_LEVEL", "INFO").upper()

_STDOUT_HANDLER_ID = log.add(
    sys.stdout, level=STDOUT_LEVEL, colorize=True,
    format="<green>{time:HH:mm:ss}</green> - "
           "<level>{level: <5}</level> | "
           "<cyan>{module}</cyan>.<cyan>{function}</cyan>"
           ":<cyan>{line}</cyan> - "
           "<level>{message}</level>", filter=InterceptHandler)

log.add(path_log, level="DEBUG",
        format="{time:HH:mm:ss} - "
               "{level: <5} | "
               "{module}.{function}:{line} - {message}",
        rotation="1 days", enqueue=True, serialize=False, encoding="utf-8", retention="10 days")


def set_stdout_level(level: str) -> None:
    """运行时调整 stdout 日志级别（用于 --debug 之类的开关）。"""
    global _STDOUT_HANDLER_ID
    level = (level or "INFO").upper()
    try:
        log.remove(_STDOUT_HANDLER_ID)
    except ValueError:
        pass
    _STDOUT_HANDLER_ID = log.add(
        sys.stdout, level=level, colorize=True,
        format="<green>{time:HH:mm:ss}</green> - "
               "<level>{level: <5}</level> | "
               "<cyan>{module}</cyan>.<cyan>{function}</cyan>"
               ":<cyan>{line}</cyan> - "
               "<level>{message}</level>", filter=InterceptHandler)
