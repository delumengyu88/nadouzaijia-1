"""客服设置: the public view for the mini program and the QR upload rules."""

from __future__ import annotations

import hashlib

from sqlalchemy.orm import Session

from nadou.v3.policy import ConfigStore

MAX_QR = 2 * 1024 * 1024
QR_TYPES = {b"\x89PNG": ("image/png", "png"), b"\xff\xd8\xff": ("image/jpeg", "jpg")}
FALLBACK_QR_PATH = "/api/v3/support/qr"


def sniff_image(body: bytes) -> tuple[str, str] | None:
    for magic, found in QR_TYPES.items():
        if body.startswith(magic):
            return found
    return None


def qr_key(body: bytes, ext: str) -> str:
    return f"support/wecom-qr-{hashlib.sha256(body).hexdigest()[:16]}.{ext}"


def public_view(session: Session, store, ttl: int) -> dict:
    c = ConfigStore.get(session, "support")
    qr_url = None
    if c["wecom_qr_key"]:
        qr_url = store.url(c["wecom_qr_key"], ttl) or FALLBACK_QR_PATH
    kf_enabled = bool(c["wechat_kf_enabled"])
    return {
        "wecom_qr_url": qr_url,
        "wecom_qr_note": c["wecom_qr_note"] if qr_url else "",
        "wechat_kf": {
            "enabled": kf_enabled,
            # contact = <button open-type="contact">; wecom = wx.openCustomerServiceChat
            "mode": ("wecom" if c["wechat_kf_url"] else "contact") if kf_enabled else None,
            "corp_id": c["wechat_kf_corp_id"] if kf_enabled else "",
            "url": c["wechat_kf_url"] if kf_enabled else "",
        },
        "work_hours": c["work_hours"],
        "reply_note": c["reply_note"],
        "faq": [{"q": r["q"], "a": r["a"]} for r in c["faq"]],
        "url_ttl": ttl if qr_url and qr_url != FALLBACK_QR_PATH else None,
    }
