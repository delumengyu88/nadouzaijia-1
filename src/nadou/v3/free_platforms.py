"""平台名是否在免费名单里。类型是否为 APP 由 listing_free 另判。

匹配是规范化后的精确相等：全半角、大小写、空格都折掉。不收「小米」「风行」这类短分类词。
ALIASES 只放明确是同一平台的完整别名。生产库里的实际存法以后再补。
"""

from nadou.v3.matching import compact

# 月月确认的 10 个免费平台，原文保持这样。
FREE_PLATFORM_NAMES = (
    "PP视频",
    "搜狐视频",
    "电影网（1905）",
    "风行网",
    "小米视频",
    "南瓜电影",
    "影视大全",
    "暴风影音",
    "爱电影视",
    "人人剧场",
)

# 明确同一平台的完整别名。短分类词不收。
ALIASES: dict[str, str] = {
    "pptv": "PP视频",
    "1905电影网": "电影网（1905）",
}

_KEYS: dict[str, str] = {}
for _name in FREE_PLATFORM_NAMES:
    _KEYS[compact(_name)] = _name
for _alias, _canonical in ALIASES.items():
    _KEYS[compact(_alias)] = _canonical


def is_free_platform(platform_name: str | None) -> bool:
    key = compact(platform_name or "")
    return bool(key) and key in _KEYS


def free_platform_name(platform_name: str | None) -> str | None:
    """名单原文。对不上返回 None。"""
    key = compact(platform_name or "")
    if not key:
        return None
    return _KEYS.get(key)
