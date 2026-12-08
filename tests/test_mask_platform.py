"""未解锁平台名：地名换成两个固定遮挡字，真名不下发。"""

import json
from uuid import uuid4

from nadou.v3.models import Listing
from nadou.v3.search import masked_platform_name
from tests.test_v3 import _search, env, v3_env  # noqa: F401


def test_carrier_names_keep_the_tail_and_hide_the_place():
    assert masked_platform_name("新疆移动", "IPTV") == "██移动"
    assert masked_platform_name("黑龙江电信", "IPTV") == "███电信"
    assert masked_platform_name("哈尔滨联通", "IPTV") == "███联通"
    assert masked_platform_name("重庆移动", "OTT") == "██移动"
    assert masked_platform_name("移动", "IPTV") == "移动"
    assert masked_platform_name("移动高清", "IPTV") == "移动高清"
    assert masked_platform_name("银河奇异果", "OTT") == "XXXX OTT"
    assert masked_platform_name("北京歌华有线", "有线") == "XXXX有线"


def test_locked_search_response_has_no_place_name(env):  # noqa: F811
    now = env.clock.now
    rows = (
        ("新疆移动", "IPTV"),
        ("黑龙江电信", "IPTV"),
        ("哈尔滨联通", "IPTV"),
        ("重庆移动", "OTT"),
        ("移动", "IPTV"),
        ("哈趣视频", "APP"),
    )
    for name, kind in rows:
        env.session.add(
            Listing(
                id=str(uuid4()),
                program_name="打码样例",
                program_title="打码样例",
                platform_raw=name,
                platform_name=name,
                platform_type=kind,
                rights_hit=False,
                status="published",
                ingested_at=now,
                publish_at=now,
                first_seen_on=now,
                last_seen_on=now,
                batch_id="mask-names",
                updated_at=now,
            )
        )
    env.session.commit()
    _, headers = env.user()
    body = _search(env, headers, ["打码样例"])
    program = next(p for block in body["results"] for p in block["programs"])
    # APP 的哈趣从 4.0.4 起在免费名单里，直接展示；其余锁定行仍按原规则打码。
    free_rows = [row for row in program["listings"] if row.get("platform_name") == "哈趣视频"]
    assert len(free_rows) == 1 and free_rows[0]["unlocked"] is True
    labels = [row["platform_label"] for row in program["listings"] if row not in free_rows]
    assert labels.count("██移动") == 2
    assert "███电信" in labels and "███联通" in labels
    plain = next(row for row in program["listings"] if row.get("platform_label") == "移动")
    assert plain["unlocked"] is False and "platform_name" not in plain
    raw = json.dumps(program, ensure_ascii=False)
    for place in ("新疆", "黑龙江", "哈尔滨", "重庆"):
        assert place not in raw
