"""平台是否免费展示。写死在代码里，不看平台类型，也不读生产库。

仓库里没有这 10 个平台的独立 ID。匹配用规范化后的名称：全半角、大小写、空格都折掉。
别名是代码、分类规则和测试种子里出现过的存法；名单原文没有出现过的，别名记在 ALIASES。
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

# 实际存法 → 名单原文。只收仓库里能查到的写法。
ALIASES: dict[str, str] = {
    "pp视频": "PP视频",
    "pptv": "PP视频",
    "搜狐": "搜狐视频",
    "1905电影网": "电影网（1905）",
    "1905": "电影网（1905）",
    "风行": "风行网",
    "小米": "小米视频",
    "小米电视": "小米视频",
    "南瓜": "南瓜电影",
    "暴风": "暴风影音",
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
