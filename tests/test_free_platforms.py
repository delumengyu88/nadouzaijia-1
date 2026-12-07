"""免费平台名单：10 个完整名，加上明确同一平台的别名。短分类词不算。"""

from nadou.v3.free_platforms import (
    ALIASES,
    FREE_PLATFORM_NAMES,
    free_platform_name,
    is_free_platform,
)


def test_the_ten_names_and_repo_spellings_map_and_other_apps_do_not():
    assert len(FREE_PLATFORM_NAMES) == 10
    for name in FREE_PLATFORM_NAMES:
        assert free_platform_name(name) == name
        assert is_free_platform(name)
    assert free_platform_name("pp视频") == "PP视频"
    assert free_platform_name("ＰＰ 视频") == "PP视频"
    assert free_platform_name("pptv") == "PP视频"
    assert free_platform_name("电影网(1905)") == "电影网（1905）"
    assert free_platform_name("1905电影网") == "电影网（1905）"
    for stored, canonical in ALIASES.items():
        assert free_platform_name(stored) == canonical
    for short in ("小米电视", "小米", "搜狐", "风行", "南瓜", "暴风", "1905", "风行TV", "暴风TV"):
        assert free_platform_name(short) is None, short
    assert free_platform_name("腾讯视频APP") is None
    assert is_free_platform("华为视频") is False
    assert is_free_platform("OPPO视频") is False
    assert is_free_platform("") is False
