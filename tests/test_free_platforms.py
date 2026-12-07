"""免费平台：生产存法和全称，规范化后精确相等。"""

from nadou.v3.free_platforms import (
    FREE_PLATFORM_NAMES,
    FREE_REQUIRES_APP,
    free_platform_name,
    is_free_platform,
    qualifies_as_free,
)


def test_exact_names_match_and_lookalikes_do_not():
    assert FREE_REQUIRES_APP is True
    for name in FREE_PLATFORM_NAMES:
        assert is_free_platform(name)
        assert free_platform_name(name) is not None
    assert free_platform_name("pp视频") == "PP视频"
    assert free_platform_name("ＰＰ 视频") == "PP视频"
    assert free_platform_name("电影网(1905)") == "电影网（1905）"
    assert free_platform_name("1905") == "1905"
    assert free_platform_name("风行") == "风行"
    assert free_platform_name("小米") == "小米"
    for rejected in ("pptv", "小米电视", "PP", "风行TV", "暴风TV", "OPPO", "oppo", "OPPO视频"):
        assert free_platform_name(rejected) is None, rejected
        assert is_free_platform(rejected) is False
    assert is_free_platform("") is False
    assert qualifies_as_free("APP", "pp视频") is True
    assert qualifies_as_free("APP", "风行") is True
    assert qualifies_as_free("OTT", "小米") is False
    assert qualifies_as_free("APP", "OPPO") is False
    assert qualifies_as_free("APP", "oppo") is False
