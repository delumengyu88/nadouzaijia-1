"""免费平台名单：10 个原文，加上仓库里能查到的存法。"""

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
    assert free_platform_name("pptv") == "PP视频"
    assert free_platform_name("电影网(1905)") == "电影网（1905）"
    assert free_platform_name("1905电影网") == "电影网（1905）"
    assert free_platform_name("风行") == "风行网"
    assert free_platform_name("小米") == "小米视频"
    assert free_platform_name("南瓜") == "南瓜电影"
    assert free_platform_name("暴风") == "暴风影音"
    assert free_platform_name("搜狐") == "搜狐视频"
    for stored, canonical in ALIASES.items():
        assert free_platform_name(stored) == canonical
    assert free_platform_name("腾讯视频APP") is None
    assert is_free_platform("华为视频") is False
    assert is_free_platform("OPPO视频") is False
    assert is_free_platform("") is False
