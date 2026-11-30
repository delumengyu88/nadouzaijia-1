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


def upstream(exc: WeChatUpstreamError, what: str) -> V3Error:
    logger.warning(
        "wechat %s failed status=%s code=%s message=%s",
        what,
        exc.status,
        exc.code,
        exc.message,
    )
    return V3Error(
        502,
        "wechat_error",
        f"微信支付{what}失败",
        wechat_code=exc.code,
        wechat_message=exc.message,
    )
