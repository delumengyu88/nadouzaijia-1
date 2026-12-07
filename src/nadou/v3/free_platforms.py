"""免费平台名。判定是规范化后精确相等，不做包含匹配。

规范化：去掉空格，全角折成半角，大小写折掉。``PP`` 因此不会命中 ``OPPO``。
生产里 ``platform_name`` 与 ``platform_raw`` 相同。小米、影视大全、人人剧场目前是 OTT；
``FREE_REQUIRES_APP`` 为真时它们会被打码。月月若改这条，只动这个常量。
"""

from nadou.v3.matching import compact

# 是否还要求平台类型为 APP。生产里有三个名单平台目前是 OTT。
FREE_REQUIRES_APP = True

# 生产里实际存的名字。
PRODUCTION_NAMES = (
    "PP视频",
    "搜狐",
    "1905",
    "风行",
    "小米",
    "南瓜",
    "影视大全",
    "暴风",
    "爱电影视",
    "人人剧场",
)

# 日后若按全称入库，这些也认。半角括号和全角括号规范化后是同一个名字。
FULL_NAMES = (
    "搜狐视频",
    "电影网（1905）",
    "电影网(1905)",
    "1905电影网",
    "风行网",
    "小米视频",
    "南瓜电影",
    "暴风影音",
)

FREE_PLATFORM_NAMES = PRODUCTION_NAMES + FULL_NAMES

_KEYS: dict[str, str] = {}
for _name in FREE_PLATFORM_NAMES:
    _key = compact(_name)
    if _key and _key not in _KEYS:
        _KEYS[_key] = _name


def is_free_platform(platform_name: str | None) -> bool:
    """名字规范化后精确等于名单中的一项。"""
    key = compact(platform_name or "")
    return bool(key) and key in _KEYS


def free_platform_name(platform_name: str | None) -> str | None:
    """对上的名单写法。对不上返回 None。"""
    key = compact(platform_name or "")
    if not key:
        return None
    return _KEYS.get(key)


def qualifies_as_free(platform_type: str | None, platform_name: str | None) -> bool:
    """名字在名单里，并且（当常量要求时）类型是 APP。"""
    if not is_free_platform(platform_name):
        return False
    if FREE_REQUIRES_APP and platform_type != "APP":
        return False
    return True
