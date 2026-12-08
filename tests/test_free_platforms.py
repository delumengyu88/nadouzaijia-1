"""免费平台：按名字决定要不要类型为 APP。小米不在名单里。"""

from nadou.v3.free_platforms import (
    FREE_RULES,
    free_platform_name,
    is_free_platform,
    qualifies_as_free,
    requires_app,
)


def test_each_name_has_its_own_app_rule():
    assert "小米" not in FREE_RULES
    assert "小米视频" not in FREE_RULES
    assert requires_app("影视大全") is False
    assert requires_app("人人剧场") is False
    for name, needed in FREE_RULES.items():
        if name in ("影视大全", "人人剧场"):
            continue
        assert needed is True, name
    assert free_platform_name("pp视频") == "PP视频"
    assert free_platform_name("ＰＰ 视频") == "PP视频"
    assert free_platform_name("搜狐视频") == "搜狐视频"
    assert free_platform_name("电影网(1905)") == "电影网（1905）"
    assert free_platform_name("1905电影网") == "1905电影网"
    assert qualifies_as_free("OTT", "影视大全") is True
    assert qualifies_as_free("OTT", "人人剧场") is True
    assert qualifies_as_free("APP", "pp视频") is True
    assert qualifies_as_free("APP", "风行") is True
    assert qualifies_as_free("OTT", "风行") is False
    assert qualifies_as_free("OTT", "小米") is False
    assert qualifies_as_free("APP", "小米") is False
    assert qualifies_as_free("APP", "小米视频") is False
    assert qualifies_as_free("APP", "OPPO") is False
    assert qualifies_as_free("APP", "oppo") is False
    for rejected in ("pptv", "小米电视", "PP", "风行TV", "暴风TV", "OPPO"):
        assert is_free_platform(rejected) is False, rejected
    assert is_free_platform("") is False


def test_haqu_is_free_only_as_app():
    for name in ("哈趣", "哈趣视频", "哈趣影视", "哈趣电影", "哈趣APP", "哈趣app", "哈 趣"):
        assert is_free_platform(name) is True, name
        assert requires_app(name) is True, name
        assert qualifies_as_free("APP", name) is True, name
        assert qualifies_as_free("OTT", name) is False, name
    assert free_platform_name("哈趣视频") == "哈趣视频"
    for rejected in ("哈趣TV", "哈趣电视", "哈"):
        assert is_free_platform(rejected) is False, rejected
