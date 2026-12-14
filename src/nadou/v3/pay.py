"""WeChat Pay JSAPI for v3 orders: prepay, query, refund, notify.

Tests replace ``build_gateway``.
"""

import json
import logging
import secrets
from datetime import datetime
from urllib.parse import quote, urlsplit

from nadou.config import get_settings
from nadou.payments.config import WeChatPaySettings, load_pay_settings
from nadou.payments.crypto import mini_program_pay_sign
from nadou.payments.gateway import HttpxWeChatPayGateway, WeChatUpstreamError, _raise_upstream
from nadou.payments.service import PayError, _decrypt_notify
from nadou.v3.errors import V3Error

logger = logging.getLogger("nadou.payments")


class V3Gateway(HttpxWeChatPayGateway):
    def refund(
        self,
        *,
        out_trade_no: str,
        out_refund_no: str,
        total_fen: int,
        refund_fen: int,
        reason: str,
        notify_url: str,
    ) -> dict:
        payload = {
            "out_trade_no": out_trade_no,
            "out_refund_no": out_refund_no,
            "reason": reason[:80],
            "notify_url": notify_url,
            "amount": {"refund": refund_fen, "total": total_fen, "currency": "CNY"},
        }
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        status, raw = self._call("POST", "/v3/refund/domestic/refunds", body)
        if status != 200:
            _raise_upstream(status, raw)
        return json.loads(raw)

    def refund_query(self, out_refund_no: str) -> dict | None:
        status, raw = self._call(
            "GET", f"/v3/refund/domestic/refunds/{quote(out_refund_no, safe='')}", b""
        )
        if status == 404:
            return None
        if status != 200:
            _raise_upstream(status, raw)
        return json.loads(raw)

    def close(self, out_trade_no: str) -> None:
        """APIv3 关单. WeChat answers 204 with no body; anything else is an upstream error."""
        number = quote(out_trade_no, safe="")
        body = json.dumps({"mchid": self.config.mchid}, separators=(",", ":")).encode()
        status, raw = self._call("POST", f"/v3/pay/transactions/out-trade-no/{number}/close", body)
        if status not in (200, 204):
            _raise_upstream(status, raw)


def build_gateway(config: WeChatPaySettings) -> V3Gateway:
    return V3Gateway(config)


def pay_config() -> WeChatPaySettings:
    config = load_pay_settings(get_settings())
    if config is None:
        raise V3Error(503, "pay_not_configured", "微信支付未配置")
    return config


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def notify_url(config: WeChatPaySettings) -> str:
    s = get_settings()
    return (
        s.wechat_notify_url_v3.strip() or _origin(config.notify_url) + "/api/v3/pay/wechat/notify"
    )


def refund_notify_url(config: WeChatPaySettings) -> str:
    s = get_settings()
    return (
        s.wechat_refund_notify_url.strip()
        or _origin(config.notify_url) + "/api/v3/pay/wechat/refund-notify"
    )


def client_pay(config: WeChatPaySettings, prepay_id: str, now: datetime) -> dict:
    timestamp = str(int(now.timestamp()))
    nonce = secrets.token_hex(16)
    package = f"prepay_id={prepay_id}"
    return {
        "timeStamp": timestamp,
        "nonceStr": nonce,
        "package": package,
        "signType": "RSA",
        "paySign": mini_program_pay_sign(
            config.private_key, config.appid, timestamp, nonce, package
        ),
    }


def decrypt_notify(config: WeChatPaySettings, body: bytes, headers, now: datetime) -> dict:
    try:
        return _decrypt_notify(config, body, headers, now)
    except PayError as exc:
        raise V3Error(exc.status_code, "notify_rejected", exc.detail) from None


# 微信退款错误码 → 后台能直接看懂的说明。未知码仍带上微信原文，避免只显示「微信支付退款失败」。
_REFUND_CODE_ZH = {
    "NOT_ENOUGH": "商户余额不足，请先往微信商户号充值后再退",
    "USER_ACCOUNT_ABNORMAL": "用户账户异常，无法原路退回",
    "FREQUENCY_LIMITED": "退款请求过于频繁，请稍后再试",
    "TRADE_OVERDUE": "订单已超过退款期限",
    "INVALID_REQUEST": "退款请求不符合微信规则",
    "RESOURCE_NOT_EXISTS": "微信侧找不到这笔支付",
    "ORDER_NOT_EXIST": "微信侧找不到这笔支付",
    "ORDERNOTEXIST": "微信侧找不到这笔支付",
    "NO_AUTH": "商户号没有退款权限",
    "SYSTEM_ERROR": "微信支付系统繁忙，请稍后再试",
    "SIGN_ERROR": "微信支付签名校验失败",
    "PARAM_ERROR": "退款参数有误",
    "MCH_NOT_EXISTS": "商户号不存在",
    "APPID_MCHID_NOT_MATCH": "应用与商户号不匹配",
    "INVALID_TRANSACTIONID": "微信交易号无效",
    "RULE_LIMIT": "这笔退款受到微信规则限制",
    "REQUEST_BLOCKED": "退款请求被微信拦截",
    "ACCOUNT_ERROR": "商户账户异常，暂时不能退款",
}


# 申请退款接口：INVALID_REQUEST 的 message 为「订单已全额退款」。
# 商户文档错误表里的 268892177 也是这一条。NOT_ENOUGH 仍是余额不足，不能单靠它判断。
_ALREADY_REFUNDED_CODES = frozenset({"268892177"})
ALREADY_REFUNDED_MESSAGE = "该订单已在微信商户平台全额退款，请勿重复操作"


def _safe_wechat_text(text: str | None) -> str | None:
    """微信自己的中文说明可以给客服看。网址和过长内容不原样露出。"""
    cleaned = (text or "").strip()
    if not cleaned or len(cleaned) > 80:
        return None
    lowered = cleaned.lower()
    if "http://" in lowered or "https://" in lowered:
        return None
    if not any("\u4e00" <= ch <= "\u9fff" for ch in cleaned):
        return None
    return cleaned


def wechat_already_fully_refunded(exc: WeChatUpstreamError) -> bool:
    code = (exc.code or "").strip()
    if code in _ALREADY_REFUNDED_CODES:
        return True
    message = exc.message or ""
    if "订单已全额退款" in message:
        return True
    return "already refunded" in message.lower()


def _refund_failure_text(exc: WeChatUpstreamError) -> str:
    code = (exc.code or "").strip()
    detail = _safe_wechat_text(exc.message)
    known = _REFUND_CODE_ZH.get(code)
    if known and detail and detail not in known:
        return f"{known}：{detail}（{code}）" if code else f"{known}：{detail}"
    if known:
        return f"{known}（{code}）" if code else known
    if detail and code:
        return f"{detail}（{code}）"
    if detail:
        return detail
    if code:
        return f"微信退款失败（{code}）"
    return "微信支付退款失败"


def upstream(exc: WeChatUpstreamError, what: str) -> V3Error:
    logger.warning(
        "wechat %s failed status=%s code=%s message=%s",
        what,
        exc.status,
        exc.code,
        exc.message,
    )
    if what == "退款" and wechat_already_fully_refunded(exc):
        logger.warning(
            "wechat refund rejected because the order is already fully refunded code=%s",
            (exc.code or "").strip() or "-",
        )
        return V3Error(
            409,
            "already_refunded_wechat",
            ALREADY_REFUNDED_MESSAGE,
            wechat_code=exc.code,
            wechat_message=exc.message,
        )
    message = _refund_failure_text(exc) if what == "退款" else f"微信支付{what}失败"
    return V3Error(
        502,
        "wechat_error",
        message,
        wechat_code=exc.code,
        wechat_message=exc.message,
    )
