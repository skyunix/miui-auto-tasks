"""
Date: 2023-12-03 02:07:29
LastEditors: Night-stars-1 nujj1042633805@gmail.com
LastEditTime: 2025-01-19 17:03:47
"""

import re
import time
from typing import Any, Dict, List, Optional, Tuple, Type

from requests_toolbelt import MultipartEncoder
from tenacity import RetryError, Retrying, stop_after_attempt

from ..config import Account
from ..data_model import (
    ApiResultHandler,
    DailyTasksResult,
    SignResultHandler,
    UserInfoResult,
)
from ..logger import log
from ..request import get, post
from ..utils import get_random_chars_as_string, is_incorrect_return


class BaseSign:
    """
    签到基类
    """

    NAME = ""
    """任务名字"""

    PARAMS = {}
    """签到参数"""

    DATA = {}
    """签到数据"""

    FORMDATA = {}
    """签到数据"""

    URL_SIGN = ""
    """签到地址"""

    AVAILABLE_SIGNS: Dict[str, Type["BaseSign"]] = {}
    """可用的子类"""

    URL_KEYWORDS: Tuple[str, ...] = ()
    """任务 jumpUrl 关键词，用于活动名称每年变化时自动匹配实现"""

    UNSUPPORTED_TASKS = (
        "抢先体验OS4 Beta版",
        "升级小米社区App至最新版本",
    )
    """仅能手动完成的任务，静默忽略）"""

    @classmethod
    def is_unsupported(cls, name: str) -> bool:
        return name in cls.UNSUPPORTED_TASKS

    @classmethod
    def match_url(cls, url: str) -> bool:
        """任务跳转链接是否属于当前任务实现"""
        url = (url or "").lower()
        return any(keyword.lower() in url for keyword in cls.URL_KEYWORDS)

    def __init__(
        self,
        account: Account,
        token: Optional[str] = None,
        name: Optional[str] = None,
        jump_url: str = "",
    ):
        self.name = name or self.NAME
        self.jump_url = jump_url
        self.cookies = account.cookies
        self.token = token
        self.user_agent = account.user_agent
        self.device = account.device
        self.device_model = account.device_model
        self.headers = {
            "Host": "api-alpha.vip.miui.com",
            "Connection": "keep-alive",
            "Pragma": "no-cache",
            "Cache-Control": "no-cache",
            "sec-ch-ua": "Not_A",
            "Accept": "application/json",
            "sec-ch-ua-mobile": "?1",
            "User-Agent": self.user_agent,
            "sec-ch-ua-platform": "Android",
            "Origin": "https://web-alpha.vip.miui.com",
            "X-Requested-With": "com.xiaomi.vipaccount",
            "Sec-Fetch-Site": "same-site",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Dest": "empty",
            "Referer": "https://web-alpha.vip.miui.com/",
            "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        self.params = {
            "ref": "vipAccountShortcut",
            "pathname": "/mio/detail",
            "version": "dev.20231205",
            "miui_version": "V816.0.23.12.11.DEV",
            "android_version": "14",
            "oaid": {
                get_random_chars_as_string(16, "0123456789abcdefghijklmnopqrstuvwxyz")
            },
            "device": account.device,
            "restrict_imei": "",
            "miui_big_version": "V816",
            "model": account.device_model,
            "androidVersion": "14",
            "miuiBigVersion": "V816",
            "miui_vip_a_ph": None,
        }

    def check_daily_tasks(self, nolog: bool = False):
        """获取每日任务状态。

        仅纳入已注册到 AVAILABLE_SIGNS 的可执行任务；活动名变化但结构相同的任务
        （如每年的盲盒活动）会按 jumpUrl 关键字自动匹配通用实现，仍未匹配的
        在非 nolog 模式下提示用户去添加实现。
        """
        try:
            task_status: List[DailyTasksResult] = []
            for attempt in Retrying(stop=stop_after_attempt(3)):
                with attempt:
                    response = get(
                        "https://api-alpha.vip.miui.com/mtop/planet/vip/member/getCheckinPageCakeList",
                        cookies=self.cookies,
                    )
                    log.debug(response.text)
                    result = response.json()
                    api_data = ApiResultHandler(result)
                    if api_data.success:
                        tasks: List[Dict[str, List[Dict[str, Any]]]] = list(
                            filter(
                                lambda x: x["head"]["title"]
                                in ["每日任务", "其他任务"],
                                api_data.data,
                            )
                        )
                        for task in tasks:
                            for daily_task in task["data"]:
                                task_name = daily_task["title"]
                                jump_url = daily_task.get("jumpUrl", "")
                                if self.is_unsupported(task_name):
                                    continue
                                if task_name not in self.AVAILABLE_SIGNS:
                                    # 活动名称每年都会变化，按跳转链接匹配通用实现
                                    matched = next(
                                        (
                                            sign
                                            for sign in set(
                                                self.AVAILABLE_SIGNS.values()
                                            )
                                            if sign.match_url(jump_url)
                                        ),
                                        None,
                                    )
                                    if matched:
                                        self.AVAILABLE_SIGNS[task_name] = matched
                                        log.debug(
                                            f"任务 {task_name} 按链接匹配到 {matched.__name__}"
                                        )
                                    else:
                                        if not nolog:
                                            log.warning(
                                                f"发现新任务：{task_name} 请添加"
                                            )
                                        continue
                                task_status.append(
                                    DailyTasksResult(
                                        name=task_name,
                                        showType=daily_task["showType"] == 0,
                                        desc=daily_task.get("desc", ""),
                                        jump_url=jump_url,
                                    )
                                )
                        return task_status
                    else:
                        if not nolog:
                            log.error(f"获取每日任务状态失败：{api_data.message}")
            return task_status
        except RetryError as error:
            if is_incorrect_return(error):
                log.exception(f"每日任务 - 服务器没有正确返回 {response.text}")
            else:
                log.exception("获取每日任务异常")
            return task_status

    def sign(self) -> Tuple[bool, str]:  # pylint: disable=too-many-branches
        """
        每日任务处理器
        """
        try:
            for attempt in Retrying(stop=stop_after_attempt(3)):
                with attempt:
                    params = self.PARAMS.copy()
                    if "miui_vip_a_ph" in self.cookies:
                        params["miui_vip_a_ph"] = self.cookies["miui_vip_a_ph"]
                    if "token" in params:
                        params["token"] = self.token
                    self.params.update(params)
                    self.params["version"] = self.user_agent.split("/")[-1]

                    if self.FORMDATA:
                        data = self.FORMDATA.copy()
                        if "miui_vip_a_ph" in self.cookies:
                            data["miui_vip_a_ph"] = self.cookies["miui_vip_a_ph"]
                        if "token" in data:
                            if self.token:
                                data["token"] = self.token
                            else:
                                log.info(f"未获取到token, 跳过{self.name}")
                                return False, "None"
                        boundary = f'----WebKitFormBoundaryZ{get_random_chars_as_string(16, "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")}'
                        data = MultipartEncoder(fields=data, boundary=boundary)
                        self.headers["Content-Type"] = data.content_type
                    elif self.DATA:
                        data = self.DATA.copy()
                        if "miui_vip_a_ph" in self.cookies:
                            data["miui_vip_a_ph"] = self.cookies["miui_vip_a_ph"]
                        if "token" in data:
                            if self.token:
                                data["token"] = self.token
                            else:
                                log.info(f"未获取到token, 跳过{self.name}")
                                return False, "None"
                    response = post(
                        self.URL_SIGN,
                        params=self.params,
                        data=data,
                        cookies=self.cookies,
                        headers=self.headers,
                    )
                    log.debug(response.text)
                    result = response.json()
                    api_data = SignResultHandler(result)
                    if api_data:
                        biz_msg = (
                            api_data.entity_message
                            if api_data.entity_message
                            else api_data.message
                        )
                        if api_data.growth:
                            log.success(f"{self.name}结果: 成长值+{api_data.growth}")
                        else:
                            log.success(f"{self.name}结果: {biz_msg}")
                        return True, "None"
                    elif api_data.ck_invalid:
                        log.error(f"{self.name}失败: Cookie无效")
                        return False, "cookie"
                    else:
                        log.error(f"{self.name}失败：{api_data.message}")
                        return False, "None"
        except RetryError as error:
            if is_incorrect_return(error):
                log.exception(f"{self.name} - 服务器没有正确返回 {response.text}")
            else:
                log.exception(f"{self.name}出错")
            return False, "None"

    def user_info(self) -> UserInfoResult:
        """获取用户信息"""
        try:
            for attempt in Retrying(stop=stop_after_attempt(3)):
                with attempt:
                    headers = {
                        "Content-Type": "application/x-www-form-urlencoded",
                        "User-Agent": self.user_agent,
                        "Request-Container-Mark": "android",
                        "Host": "api-alpha.vip.miui.com",
                        "Connection": "Keep-Alive",
                    }

                    response = get(
                        "https://api-alpha.vip.miui.com/mtop/planet/vip/homepage/mineInfo",
                        cookies=self.cookies,
                        headers=headers,
                    )
                    log.debug(response.text)
                    result = response.json()
                    api_data = ApiResultHandler(result)
                    if api_data.success:
                        return UserInfoResult(**api_data.data)
                    else:
                        log.error(f"获取用户信息失败：{api_data.message}")
                        return UserInfoResult()
        except RetryError as error:
            if is_incorrect_return(error):
                log.exception(f"用户信息 - 服务器没有正确返回 {response.text}")
            else:
                log.exception("获取用户信息异常")
            return UserInfoResult()


# pylint: disable=trailing-whitespace
class CheckIn(BaseSign):
    """
    每日签到
    """

    NAME = "每日签到"

    PARAMS = {
        "ref": "vipAccountShortcut",
        "pathname": "/mio/checkIn",
        "version": "dev.231026",
        "miui_vip_a_ph": "{miui_vip_a_ph}",
    }

    FORMDATA = {"miui_vip_a_ph": "{miui_vip_a_ph}", "token": "{token}"}
    URL_SIGN = "https://api-alpha.vip.miui.com/mtop/planet/vip/user/checkinV2"


class BrowsePost(BaseSign):
    """
    浏览帖子超过10秒
    """

    NAME = "浏览帖子超过10秒"

    PARAMS = {
        "ref": "vipAccountShortcut",
        "pathname": "/mio/detail",
        "version": "dev.231026",
        "miui_vip_a_ph": "{miui_vip_a_ph}",
    }
    FORMDATA = {"action": "BROWSE_POST_10S", "miui_vip_a_ph": "{miui_vip_a_ph}"}
    URL_SIGN = "https://api-alpha.vip.miui.com/mtop/planet/vip/member/addCommunityGrowUpPointByActionV2"


class BrowseUserPage(BaseSign):
    """
    浏览个人主页10s
    """

    NAME = "浏览个人主页10s"

    PARAMS = {
        "ref": "vipAccountShortcut",
        "pathname": "/mio/detail",
        "version": "dev.231026",
        "miui_vip_a_ph": "{miui_vip_a_ph}",
    }
    FORMDATA = {
        "action": "BROWSE_SPECIAL_PAGES_USER_HOME",
        "miui_vip_a_ph": "{miui_vip_a_ph}",
    }
    URL_SIGN = "https://api-alpha.vip.miui.com/mtop/planet/vip/member/addCommunityGrowUpPointByActionV2"


class BrowseSpecialPage(BaseSign):
    """
    浏览指定专题页
    """

    NAME = "浏览指定专题页"

    PARAMS = {
        "ref": "vipAccountShortcut",
        "pathname": "/mio/detail",
        "version": "dev.231026",
        "miui_vip_a_ph": "{miui_vip_a_ph}",
    }
    FORMDATA = {
        "action": "BROWSE_SPECIAL_PAGES_SPECIAL_PAGE",
        "miui_vip_a_ph": "{miui_vip_a_ph}",
    }
    URL_SIGN = "https://api-alpha.vip.miui.com/mtop/planet/vip/member/addCommunityGrowUpPointByActionV2"


class BrowseVideoPost(BaseSign):
    """
    浏览指定页面的多个视频超过5分钟（中途退出重新计算时间）
    """

    NAME = "浏览指定页面的多个视频超过5分钟（中途退出重新计算时间）"

    PARAMS = {
        "ref": "vipAccountShortcut",
        "pathname": "/mio/detail",
        "version": "dev.231026",
        "miui_vip_a_ph": "{miui_vip_a_ph}",
    }
    FORMDATA = {"action": "BROWSE_VIDEO_POST", "miui_vip_a_ph": "{miui_vip_a_ph}"}
    URL_SIGN = "https://api-alpha.vip.miui.com/mtop/planet/vip/member/addCommunityGrowUpPointByActionV2"


class BoardFollow(BaseSign):
    """
    加入小米圈子
    """

    NAME = "加入小米圈子"

    PARAMS = {
        "pathname": "/mio/allboard",
        "version": "dev.20051",
        "boardId": "558495",
        "miui_vip_a_ph": "{miui_vip_a_ph}",
    }

    URL_SIGN = "https://api-alpha.vip.miui.com/api/community/board/follow"


class BoardUnFollow(BaseSign):
    """
    退出小米圈子
    """

    NAME = "退出小米圈子"

    PARAMS = {
        "pathname": "/mio/allboard",
        "version": "dev.20051",
        "boardId": "558495",
        "miui_vip_a_ph": "{miui_vip_a_ph}",
    }

    URL_SIGN = "https://api-alpha.vip.miui.com/api/community/board/unfollow"


class ThumbUp(BaseSign):
    """
    点赞他人帖子
    """

    NAME = "点赞他人帖子"

    FORMDATA = {
        "postId": "36625780",
        "sign": "36625780",
        "timestamp": int(round(time.time() * 1000)),
    }

    URL_SIGN = "https://api-alpha.vip.miui.com/mtop/planet/vip/content/announceThumbUp"


class CarrotPull(BaseSign):
    """
    参与拔萝卜获得奖励
    """

    NAME = "参与拔萝卜获得奖励"
    FORMDATA = {"miui_vip_a_ph": "{miui_vip_a_ph}"}
    URL_SIGN = "https://api-alpha.vip.miui.com/api/carrot/pull"


class WxSign(BaseSign):
    """
    微信签到
    """

    NAME = "小米社区微信小程序签到获成长值"
    PARAMS = {"miui_vip_a_ph": "{miui_vip_a_ph}"}
    DATA = {"action": "WECHAT_CHECKIN_TASK"}
    URL_SIGN = "https://api-alpha.vip.miui.com/mtop/planet/vip/member/addCommunityGrowUpPointByActionV2"


class LotteryDraw(BaseSign):
    """
    通用盲盒抽奖活动（新年活动等）

    活动页面、接口结构每年基本一致，仅活动名与 activityKey 会变化：
    - 任务通过 jumpUrl 中的 blindBox 关键字自动匹配，无需按年份新增类
    - 新活动若更换了页面路径，只需调整 PATHNAME_SIGN_UP / PATHNAME_LOTTERY
    """

    NAME = "参与新年活动，获得精彩好礼"

    URL_KEYWORDS = ("blindbox",)
    """活动链接关键字，匹配所有盲盒类活动（大小写不敏感）"""

    PARAMS = {
        "ref": "vipAccountShortcut",
        "pathname": "/mio/blindBox/lottery",
        "version": "dev.260106",
        "miui_vip_ph": "{miui_vip_ph}",
    }

    PATHNAME_SIGN_UP = "/mio/blindBox/signUp"
    """报名页 pathname"""
    PATHNAME_LOTTERY = "/mio/blindBox/lottery"
    """抽奖页 pathname"""

    URL_ALREADY_SIGN_UP = (
        "https://api.vip.miui.com/mtop/planet/blindbox/alreadySignUp"
    )
    URL_SIGN_UP = "https://api.vip.miui.com/mtop/planet/blindbox/signUp"
    URL_PAGE = "https://api.vip.miui.com/mtop/planet/blindbox/lottery/page"
    URL_SIGN = "https://api.vip.miui.com/mtop/planet/blindbox/lottery/draw"

    MAX_DRAW = 20
    """单次运行最大抽奖次数，防止异常时无限循环"""

    DRAW_INTERVAL = 4
    """每次抽奖间隔（秒），避免触发“操作频繁”限制"""

    SCORE_PER_UNLOCK = 18
    """每提升 18 成长值可获得 1 次解锁（抽奖）机会"""

    def __init__(
        self,
        account: Account,
        token: Optional[str] = None,
        name: Optional[str] = None,
        jump_url: str = "",
    ):
        super().__init__(account, token, name, jump_url)
        self.activity_key = ""
        match = re.search(r"[?&]activityKey=([^&]+)", jump_url or "")
        if match:
            self.activity_key = match.group(1)

    def _ph_name(self) -> str:
        """当前 H5 盲盒接口使用 miui_vip_ph，旧版 Cookie 只有 miui_vip_a_ph"""
        return (
            "miui_vip_ph"
            if self.cookies.get("miui_vip_ph")
            else "miui_vip_a_ph"
        )

    def _headers(self) -> Dict[str, str]:
        """盲盒接口域名为 api.vip.miui.com，需覆盖基类的 Host/Origin"""
        headers = self.headers.copy()
        headers["Host"] = "api.vip.miui.com"
        headers["Origin"] = "https://web.vip.miui.com"
        headers["Referer"] = "https://web.vip.miui.com/"
        return headers

    def _prepare_params(self, pathname: str = PATHNAME_LOTTERY) -> Dict[str, str]:
        """构造请求参数"""
        ph_name = self._ph_name()
        params = {
            "ref": self.PARAMS["ref"],
            "pathname": pathname,
            "version": self.PARAMS["version"],
            ph_name: self.cookies.get(ph_name, ""),
        }
        # 小程序/App 的 User-Agent 中带有版本号，优先使用它
        match = re.search(r"app/vipaccount/([^\s;]+)", self.user_agent)
        if match:
            params["version"] = match.group(1)
        return params

    def _post_form(
        self,
        url: str,
        pathname: str,
        fields: Optional[Dict[str, str]] = None,
    ):
        """使用 multipart 表单发送 POST 请求（携带 ph 与可选字段）"""
        ph_name = self._ph_name()
        data = {ph_name: self.cookies.get(ph_name, "")}
        if fields:
            data.update({key: value for key, value in fields.items() if value})
        boundary = f'----WebKitFormBoundaryZ{get_random_chars_as_string(16, "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")}'
        encoder = MultipartEncoder(fields=data, boundary=boundary)
        headers = self._headers()
        headers["Content-Type"] = encoder.content_type
        return post(
            url,
            params=self._prepare_params(pathname),
            data=encoder,
            cookies=self.cookies,
            headers=headers,
        )

    def _sign_up(self) -> bool:
        """报名活动"""
        try:
            for attempt in Retrying(stop=stop_after_attempt(3)):
                with attempt:
                    response = self._post_form(
                        self.URL_SIGN_UP,
                        self.PATHNAME_SIGN_UP,
                        {"device": self.device, "signUpDevice": self.device},
                    )
                    log.debug(response.text)
                    api_data = ApiResultHandler(response.json())
                    if api_data.status == 401:
                        log.error(
                            f"{self.name}报名失败: Cookie 无效或缺少 miui_vip_ph 会话"
                        )
                        return False
                    if api_data.success:
                        if api_data.data is False:
                            log.info(f"{self.name}: 已报名，无需重复报名")
                        else:
                            log.success(f"{self.name}: 报名成功")
                        return True
                    log.error(f"{self.name}报名失败：{api_data.message}")
                    return False
        except RetryError:
            log.exception(f"{self.name}报名异常")
            return False

    def _draw_once(self) -> Tuple[bool, str]:
        """执行一次抽奖"""
        response = self._post_form(self.URL_SIGN, self.PATHNAME_LOTTERY)
        log.debug(response.text)
        api_data = SignResultHandler(response.json())
        if api_data:
            award = ""
            if isinstance(api_data.data, dict):
                award = api_data.data.get("awardName", "").replace("<br>", " ")
            log.success(
                f"{self.name}结果: 抽中 {award}"
                if award
                else f"{self.name}结果: {api_data.message}"
            )
            return True, "None"
        elif api_data.ck_invalid:
            log.error(f"{self.name}失败: Cookie无效")
            return False, "cookie"
        elif "频繁" in api_data.message:
            log.warning(f"{self.name}: {api_data.message}")
            return False, "busy"
        else:
            log.error(f"{self.name}失败：{api_data.message}")
            return False, "None"

    def sign(self) -> Tuple[bool, str]:
        """大抽奖任务处理器：检查报名 -> 获取剩余次数 -> 循环抽奖"""
        response = None
        try:
            if self.activity_key:
                log.debug(f"{self.name}: activityKey={self.activity_key}")
            # 1. 检查是否已报名活动，未报名则自动报名
            for attempt in Retrying(stop=stop_after_attempt(3)):
                with attempt:
                    response = get(
                        self.URL_ALREADY_SIGN_UP,
                        params=self._prepare_params(self.PATHNAME_SIGN_UP),
                        cookies=self.cookies,
                        headers=self._headers(),
                    )
                    log.debug(response.text)
                    sign_up_data = ApiResultHandler(response.json())
                    if sign_up_data.status == 401:
                        log.error(
                            f"{self.name}失败: Cookie 无效或缺少 miui_vip_ph 会话"
                        )
                        return False, "cookie"
                    if not sign_up_data.success:
                        log.error(f"{self.name}检查报名状态失败：{sign_up_data.message}")
                        return False, "None"
                    if not sign_up_data.data:
                        log.info(f"{self.name}尚未报名，尝试自动报名")
                        if not self._sign_up():
                            return False, "None"

            # 2. 获取抽奖页面信息，得到剩余抽奖次数与成长值
            draw_count = 0
            score = 0
            for attempt in Retrying(stop=stop_after_attempt(3)):
                with attempt:
                    response = get(
                        self.URL_PAGE,
                        params=self._prepare_params(self.PATHNAME_LOTTERY),
                        cookies=self.cookies,
                        headers=self._headers(),
                    )
                    log.debug(response.text)
                    page_data = ApiResultHandler(response.json())
                    if not page_data.success:
                        log.error(f"获取{self.name}页面失败：{page_data.message}")
                        return False, "None"
                    if isinstance(page_data.data, dict):
                        draw_count = page_data.data.get("unlockCnt", 0) or 0
                        score = page_data.data.get("score", 0) or 0

            if draw_count <= 0:
                # 无可用次数时，根据成长值提示距下次解锁还差多少
                need = self.SCORE_PER_UNLOCK - (score % self.SCORE_PER_UNLOCK)
                log.info(
                    f"{self.name}: 暂无可用抽奖次数，当前成长值 {score}，"
                    f"再提升 {need} 成长值可获得 1 次解锁机会"
                )
                return True, "None"

            # 3. 循环抽奖，直到次数用尽或抽奖失败
            log.info(f"{self.name}: 剩余 {draw_count} 次抽奖机会")
            status, reason = True, "None"
            total = min(draw_count, self.MAX_DRAW)
            index = 0
            busy_retries = 0
            while index < total:
                if index > 0:
                    time.sleep(self.DRAW_INTERVAL)
                status, reason = self._draw_once()
                if status:
                    index += 1
                    busy_retries = 0
                    continue
                if reason == "busy" and busy_retries < 3:
                    # 操作频繁，等待后重试当前次（不消耗次数）
                    busy_retries += 1
                    time.sleep(self.DRAW_INTERVAL)
                    continue
                break
            return (status, reason) if reason != "busy" else (True, "None")
        except RetryError as error:
            if is_incorrect_return(error):
                log.exception(
                    f"{self.name} - 服务器没有正确返回 {response.text if response else ''}"
                )
            else:
                log.exception(f"{self.name}出错")
            return False, "None"


# 注册签到任务
BaseSign.AVAILABLE_SIGNS[WxSign.NAME] = WxSign
BaseSign.AVAILABLE_SIGNS[CheckIn.NAME] = CheckIn
BaseSign.AVAILABLE_SIGNS[BrowsePost.NAME] = BrowsePost
BaseSign.AVAILABLE_SIGNS[BrowseVideoPost.NAME] = BrowseVideoPost
BaseSign.AVAILABLE_SIGNS[BrowseUserPage.NAME] = BrowseUserPage
BaseSign.AVAILABLE_SIGNS[BrowseSpecialPage.NAME] = BrowseSpecialPage
BaseSign.AVAILABLE_SIGNS[BoardFollow.NAME] = BoardFollow
BaseSign.AVAILABLE_SIGNS[BoardUnFollow.NAME] = BoardUnFollow
BaseSign.AVAILABLE_SIGNS[ThumbUp.NAME] = ThumbUp
BaseSign.AVAILABLE_SIGNS[CarrotPull.NAME] = CarrotPull
BaseSign.AVAILABLE_SIGNS[LotteryDraw.NAME] = LotteryDraw
