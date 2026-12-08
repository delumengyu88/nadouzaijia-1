"""免费平台。判定是规范化后精确相等，不做包含匹配。

规范化：去掉空格，全角折成半角，大小写折掉。``PP`` 因此不会命中 ``OPPO``。
每个名字自己决定要不要类型为 APP。小米不在名单里，任何类型都打码。
影视大全、人人剧场不要求 APP（生产里是 OTT）。其余要求类型是 APP。
"""

from nadou.v3.matching import compact

# 名字 → 是否要求类型为 APP。值为 False 时，任何类型都免费。
FREE_RULES: dict[str, bool] = {
    "PP视频": True,
    "搜狐": True,
    "搜狐视频": True,
    "1905": True,
    "电影网（1905）": True,
    "电影网(1905)": True,
    "1905电影网": True,
    "风行": True,
    "风行网": True,
    "南瓜": True,
    "南瓜电影": True,
    "暴风": True,
    "暴风影音": True,
    "爱电影视": True,
    "哈趣": True,
    "哈趣视频": True,
    "哈趣影视": True,
    "哈趣电影": True,
    "哈趣APP": True,
    "影视大全": False,
    "人人剧场": False,
}

_RULES: dict[str, bool] = {}
_LABELS: dict[str, str] = {}
for _name, _requires_app in FREE_RULES.items():
    _key = compact(_name)
    if not _key or _key in _RULES:
        continue
    _RULES[_key] = _requires_app
    _LABELS[_key] = _name


def is_free_platform(platform_name: str | None) -> bool:
    """名字规范化后精确等于名单中的一项。不含类型条件。"""
    key = compact(platform_name or "")
    return bool(key) and key in _RULES


def free_platform_name(platform_name: str | None) -> str | None:
    """对上的名单写法。对不上返回 None。"""
    key = compact(platform_name or "")
    if not key:
        return None
    return _LABELS.get(key)


def requires_app(platform_name: str | None) -> bool | None:
    """该名字是否要求类型为 APP。不在名单里返回 None。"""
    key = compact(platform_name or "")
    if not key:
        return None
    return _RULES.get(key)


def qualifies_as_free(platform_type: str | None, platform_name: str | None) -> bool:
    """名字在名单里；若该名字要求 APP，类型也必须是 APP。"""
    needed = requires_app(platform_name)
    if needed is None:
        return False
    return (not needed) or platform_type == "APP"
