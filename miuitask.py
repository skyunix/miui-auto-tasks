"""
Author: Night-stars-1 nujj1042633805@gmail.com
Date: 2024-02-21 22:50:45
LastEditTime: 2025-01-19 17:09:37
LastEditors: Night-stars-1 nujj1042633805@gmail.com
"""

import argparse

from tenacity import Retrying, stop_after_attempt

from utils.api.login import Login
from utils.api.sign import BaseSign, CheckIn
from utils.config import ConfigManager
from utils.logger import InterceptHandler, log, set_stdout_level
from utils.request import notify_me
from utils.system_info import print_info
from utils.utils import get_token

_conf = ConfigManager.data_obj


def _parse_args() -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        prog="miuitask",
        description="小米社区自动签到",
    )
    parser.add_argument(
        "-d", "--debug",
        action="store_true",
        help="启用 DEBUG 日志，终端同步输出接口请求/响应原始内容",
    )
    return parser.parse_args()


def main():
    """启动签到"""
    args = _parse_args()
    if args.debug:
        set_stdout_level("DEBUG")
        log.debug("DEBUG 日志已启用（终端 stdout level = DEBUG）")
    print_info()
    for account in _conf.accounts:
        try:
            for attempt in Retrying(stop=stop_after_attempt(2)):
                with attempt:
                    login_obj = Login(account)
                    if cookies := login_obj.login():
                        login_obj.checkin_info()
                        sign_obj = BaseSign(account)
                        daily_tasks = sign_obj.check_daily_tasks()
                        sign_task_obj = sign_obj.AVAILABLE_SIGNS  # 签到任务对象合集
                        for task in daily_tasks:
                            log.info(f"开始执行{task.name}任务")
                            if task.showType:
                                log.info(f"{task.name}任务已完成")
                                continue
                            if not (
                                task_obj := sign_task_obj.get(task.name)
                            ):  # 签到任务对象
                                log.error(f"未找到{task.name}任务")
                                continue
                            if not getattr(account, task_obj.__name__):
                                log.info(f"任务{task.name}被禁用")
                                continue
                            token = (
                                get_token(cookies["cUserId"])
                                if task_obj == CheckIn
                                else None
                            )
                            status, reason = task_obj(
                                account,
                                token,
                                name=task.name,
                                jump_url=task.jump_url,
                            ).sign()
                            if not status and reason == "cookie":
                                log.warning(
                                    f"任务{task.name}上报 Cookie 失效，跳过该任务继续后续"
                                )
                                continue
                        user_info = sign_obj.user_info()
                        log.info(f"{user_info.title} 成长值: {user_info.point}")
        except ValueError as e:
            log.error(e)
    notify_me(InterceptHandler.message)


if __name__ == "__main__":
    main()
