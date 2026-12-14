# 那豆在架 接口文档 v1（v3.7）

- 范围：v3.7 小程序接口（/api/v3/*）和后台工作台接口（/api/v1/admin/v3/*）。分支 feat/v3.7-backend，已部署生产（2026-11-30）。
- 示例输出由本地样例数据实际调用生成（脚本 techdoc/api_capture.py），ID、单号为样例值；数组只保留前两项，“…”表示省略。
- 鉴权：用户端 Header Authorization: Bearer <token>（/api/v1/auth/wechat/login 获取）；后台用登录写入的 Cookie，或同样带 Bearer。后台角色 support 处理订单、数据复核、平台归类、片单复核；admin 另可改配置、维权片单、加减豆。
- 错误格式：v3 接口统一 {"code":"…","message":"…"}，HTTP 状态码见各接口；后台 401/403 沿用 {"detail":"…"}。参数校验失败为 422（FastAPI 默认格式）。
- 时间：一律 ISO 8601，北京时间 +08:00。金额 amount_fen 单位为分；豆为整数，1 豆 = 18 元（可配置）。
- 打码口径：未解锁节目在任何接口都只有 listing_id、platform_label（“XXXX”+平台类型）、platform_type、period（近N个月内）、thumb_url 五个字段，不返回省份、平台名、运营商、具体日期和原图地址。
- 幂等：扣豆、下单接口带 request_id（8–64 位，前端每次确认生成一个，重试沿用），同一 request_id 只扣一次，返回 replayed=true。
- 旧会员接口：NADOU_LEGACY_MEMBERSHIP=0（默认）时，会员、档位、邀请、旧检索和旧支付接口不注册；登录、/auth/me、健康检查、xpay 推送和后台沿用。

## 接口总览

| 方法 | 路径 | 鉴权 | 原型页 |
|---|---|---|---|
| POST | `/api/v1/auth/wechat/login` | 无 | U01 |
| GET | `/api/v1/auth/me` | 用户 Bearer | U20 |
| GET | `/api/v3/home` | 无 | U02 |
| GET | `/api/v3/pricing` | 无 | U02 U36 U38 U39 U14 |
| GET | `/api/v3/support` | 无 | 客服页 |
| GET | `/api/v3/support/qr` | 无 | 客服页（兜底） |
| POST | `/api/v3/search/parse` | 用户 Bearer | U03 |
| POST | `/api/v3/search` | 用户 Bearer | U05 U06 U07 U08 U09 U13 U15 |
| GET | `/api/v3/searches` | 用户 Bearer | U21 |
| GET | `/api/v3/searches/{search_id}` | 用户 Bearer | U22 |
| GET | `/api/v3/searches/{search_id}/export` | 用户 Bearer | U22 |
| POST | `/api/v3/recognize/jobs` | 用户 Bearer | — |
| GET | `/api/v3/recognize/jobs` | 用户 Bearer | — |
| GET | `/api/v3/recognize/jobs/{job_id}` | 用户 Bearer | — |
| PATCH | `/api/v3/recognize/jobs/{job_id}/items` | 用户 Bearer | — |
| POST | `/api/v3/recognize/jobs/{job_id}/confirm` | 用户 Bearer | — |
| POST | `/api/v3/recognize/jobs/{job_id}/escalate` | 用户 Bearer | — |
| DELETE | `/api/v3/recognize/jobs/{job_id}` | 用户 Bearer | — |
| POST | `/api/v3/unlock/quote` | 用户 Bearer | U38 U38b |
| POST | `/api/v3/unlock` | 用户 Bearer | U38 U38b U13 |
| GET | `/api/v3/unlocks` | 用户 Bearer | U24 |
| GET | `/api/v3/clues` | 用户 Bearer | U23 |
| GET | `/api/v3/listings/{listing_id}` | 用户 Bearer | U14 |
| GET | `/api/v3/listings/{listing_id}/image` | 用户 Bearer | U06 U13 U14 |
| GET | `/api/v3/beans` | 用户 Bearer | U32 |
| GET | `/api/v3/recharge/packages` | 无 | U33 |
| POST | `/api/v3/recharge/orders` | 用户 Bearer | U33 U34 |
| POST | `/api/v3/source/quote` | 用户 Bearer | U15 U39 U39b U14 |
| POST | `/api/v3/source/orders` | 用户 Bearer | U39 U14 U19 |
| POST | `/api/v3/evidence/orders` | 用户 Bearer | U14 U19 |
| GET | `/api/v3/orders` | 用户 Bearer | U24 U25 U27 U32 |
| GET | `/api/v3/orders/{order_no}` | 用户 Bearer | U26a U26b U26 U28a U28 U29 U30 U31 |
| GET | `/api/v3/orders/{order_no}/pdf` | 用户 Bearer | U26 U29 |
| POST | `/api/v3/orders/{order_no}/sync` | 用户 Bearer | U34 U19 |
| POST | `/api/v3/pay/wechat/notify` | 微信支付回调签名 | — |
| POST | `/api/v3/pay/wechat/refund-notify` | 微信支付回调签名 | — |
| GET/POST | `/api/v1/xpay/notify` | 微信消息推送签名 | — |
| POST | `/api/v1/admin/auth/login` | 无 | A00 |
| POST | `/api/v1/admin/auth/logout` | 后台登录（support / admin） | A00 |
| GET | `/api/v1/admin/auth/me` | 后台登录（support / admin） | A00 |
| GET | `/api/v1/admin/audit-logs` | 后台登录（support / admin） | A05 |
| GET | `/api/v1/admin/v3/overview` | 后台登录（support / admin） | A01 A03 |
| GET | `/api/v1/admin/v3/ingest/batches` | 后台登录（support / admin） | A03 |
| POST | `/api/v1/admin/v3/ingest/matrix` | 后台登录（仅 admin） | A03 |
| GET | `/api/v1/admin/v3/listings` | 后台登录（support / admin） | A03 |
| PATCH | `/api/v1/admin/v3/listings/{listing_id}` | 后台登录（support / admin） | A03 |
| GET | `/api/v1/admin/v3/platforms` | 后台登录（support / admin） | A03 |
| PUT | `/api/v1/admin/v3/platforms/{platform_raw}` | 后台登录（support / admin） | A03 |
| GET | `/api/v1/admin/v3/rights` | 后台登录（support / admin） | A03 |
| POST | `/api/v1/admin/v3/rights` | 后台登录（仅 admin） | A03 |
| GET | `/api/v1/admin/v3/config/{key}` | 后台登录（support / admin） | A02 A03 |
| PUT | `/api/v1/admin/v3/config/{key}` | 后台登录（仅 admin） | A02 A03 |
| GET | `/api/v1/admin/v3/orders` | 后台登录（support / admin） | A01 |
| GET | `/api/v1/admin/v3/orders/export` | 后台登录（support / admin） | A01 |
| GET | `/api/v1/admin/v3/orders/evidence-expiring` | 后台登录（support / admin） | A01 |
| GET | `/api/v1/admin/v3/orders/{order_no}` | 后台登录（support / admin） | A01 |
| POST | `/api/v1/admin/v3/orders/{order_no}/accept` | 后台登录（support / admin） | A01 |
| PUT | `/api/v1/admin/v3/orders/{order_no}/deliverable` | 后台登录（support / admin） | A01 |
| PUT | `/api/v1/admin/v3/orders/{order_no}/pdf` | 后台登录（support / admin） | A01 |
| POST | `/api/v1/admin/v3/orders/{order_no}/complete` | 后台登录（support / admin） | A01 |
| POST | `/api/v1/admin/v3/orders/{order_no}/not-retrieved` | 后台登录（support / admin） | A01 |
| POST | `/api/v1/admin/v3/orders/{order_no}/refund-sync` | 后台登录（support / admin） | A01 |
| PUT | `/api/v1/admin/v3/orders/{order_no}/note` | 后台登录（support / admin） | A01 |
| GET | `/api/v1/admin/v3/users` | 后台登录（support / admin） | A04 |
| GET | `/api/v1/admin/v3/users/{user_id}` | 后台登录（support / admin） | A04 |
| POST | `/api/v1/admin/v3/users/{user_id}/adjust` | 后台登录（仅 admin） | A04 |
| GET | `/api/v1/admin/v3/users/{user_id}/bean-refund` | 后台登录（仅 admin） | A04 |
| POST | `/api/v1/admin/v3/users/{user_id}/bean-refund` | 后台登录（仅 admin） | A04 |
| GET | `/api/v1/admin/v3/recognize/jobs` | 后台登录（support / admin） | — |
| GET | `/api/v1/admin/v3/recognize/jobs/{job_id}` | 后台登录（support / admin） | — |
| POST | `/api/v1/admin/v3/recognize/jobs/{job_id}/claim` | 后台登录（support / admin） | — |
| POST | `/api/v1/admin/v3/recognize/jobs/{job_id}/resolve` | 后台登录（support / admin） | — |
| POST | `/api/v1/admin/v3/recognize/jobs/{job_id}/note` | 后台登录（support / admin） | — |

## 一、登录与首页

### POST `/api/v1/auth/wechat/login`

小程序 wx.login 换登录态。沿用现有接口。

- 鉴权：无
- 原型页：U01
- 输入：body：code（wx.login 返回）
- 错误码：400 code 无效；502 微信接口失败

示例输出：

```
{"token":"…","token_type":"bearer","expires_at":"…","user":{…}}
```

### GET `/api/v1/auth/me`

当前用户资料。沿用现有接口。

- 鉴权：用户 Bearer
- 原型页：U20
- 输入：无
- 错误码：401 unauthorized

示例输出：

```
{"id":"…","display_name":"…",…}
```

### GET `/api/v3/home`

首页数据：覆盖平台数、数据更新到哪天。

- 鉴权：无
- 原型页：U02
- 输入：无
- 错误码：—

示例输出：

```
HTTP 200
{
 "platform_count": 7,
 "data_updated_to": "2026-11-01"
}
```

### GET `/api/v3/pricing`

当前价格口径（后台可改），前端据此显示豆数和文案。

- 鉴权：无
- 原型页：U02 U36 U38 U39 U14
- 输入：无
- 错误码：—

示例输出：

```
HTTP 200
{
 "unlock_scope": "search",
 "unlock_beans": 1,
 "source_mode": "beans",
 "source_beans": 10,
 "source_fen": null,
 "source_discount_rate": 0.5,
 "source_discount_min_programs": 2,
 "evidence_fen": 50000,
 "evidence_price_beans": 28,
 "evidence_refund_days": 30,
 "evidence_auto_refund": false,
 "recharge_channel": "jsapi",
 "recharge_channel_ios": "jsapi",
 "recharge_channel_android": "jsapi",
 "evidence_channel": "jsapi",
 "evidence_channel_ios": "jsapi",
 "evidence_channel_android": "jsapi",
 "source_channel": "jsapi"
}
```

通道按客户端系统分流：充值、取证下单必须传 `client_os`（`ios` 或 `android`），服务端校验后取对应通道。生产现行（2026-11-29 起，新商户号 1005369684）：充值 iOS / 安卓都走 jsapi 微信支付；取证 iOS / 安卓都走 jsapi，每条 `evidence_fen`=50000（¥500）。后台改通道即可切回 xpay 或扣豆（`evidence_channel_*=beans` 时按 `evidence_price_beans` 扣豆），不用发版。代码默认值仍是取证扣豆、充值 xpay，生产以库里的配置为准。`recharge_channel` / `evidence_channel` 为未传系统时的兜底。存量 jsapi 取证单仍按微信支付原路退款。来源默认扣豆，不走支付通道。`evidence_auto_refund` 为超过交付期限自动退款的开关（豆订单退豆，微信订单原路退），默认关闭。

### GET `/api/v3/support`

客服页内容，后台「客服设置」维护。

- 鉴权：无
- 输入：无
- 错误码：—

示例输出（已上传二维码、使用小程序自带客服）：

```
HTTP 200
{
 "wecom_qr_url": "https://nadouzaijia-prod-1439562801.cos.ap-guangzhou.myqcloud.com/support/wecom-qr-1a2b3c4d5e6f7a8b.png?q-sign-algorithm=sha1&…",
 "wecom_qr_note": "扫码添加企业微信客服",
 "wechat_kf": {
  "enabled": true,
  "mode": "contact",
  "corp_id": "",
  "url": ""
 },
 "work_hours": "工作日 9:30–18:30",
 "reply_note": "非工作时间留言，次个工作日内回复",
 "faq": [
  {"q": "搜索收费吗？", "a": "搜索免费。解锁和获取来源按次扣豆。"},
  …
 ],
 "url_ttl": 300
}
```

- `wecom_qr_url`：私有桶签名链接，`url_ttl` 秒后失效，每次进页面重新取。未上传二维码时为 `null`，`wecom_qr_note` 为空串，前端不显示二维码区域，只显示微信客服按钮。存储不能签名时（本地开发）返回 `/api/v3/support/qr`，`url_ttl` 为 `null`。
- `wechat_kf.enabled=false`：不显示微信客服按钮。
- `wechat_kf.mode`：`contact` 用 `<button open-type="contact">`（小程序自带客服）；`wecom` 用 `wx.openCustomerServiceChat({ extInfo: { url }, corpId })` 打开企业微信客服；`enabled=false` 时为 `null`。
- `faq`：按数组顺序展示，最多 20 条。

### GET `/api/v3/support/qr`

二维码图片兜底（存储不能签名时用）。返回 image/png 或 image/jpeg；未配置时 404 `not_found`。

## 二、检索

### POST `/api/v3/search/parse`

批量检索的文件/粘贴解析成片名列表，最多 200 个，自动去重。

- 鉴权：用户 Bearer
- 原型页：U03
- 输入：原始 body：xlsx、csv 或纯文本；Content-Type 对应设置
- 错误码：401 unauthorized；422 bad_file

示例输出：

```
HTTP 200
{
 "titles": [
  "狂飙",
  "三体",
  "…"
 ],
 "invalid_rows": [
  {
   "row": 4,
   "text": "???"
  }
 ],
 "truncated": false
}
```

### POST `/api/v3/search`

从首页发起一次新检索并保存检索记录（返回 search_id）。默认口径下，即便以前解锁过同一节目，本次结果仍是打码的，需要再扣豆。未解锁的节目只返回打码结果：platform_label 形如“XXXX有线”“XXXX IPTV”，不含省份、平台名、运营商字段；period 为“近N个月内”；thumb_url 为毛玻璃缩略图的签名地址。已解锁的节目返回真实平台名、日期和截图。

- 鉴权：用户 Bearer
- 原型页：U05 U06 U07 U08 U09 U13 U15
- 输入：body：names（片名数组，1–200）
- 错误码：401 unauthorized；422 empty_query / 参数校验

示例输出：

```
HTTP 200
{
 "searched_at": "2026-11-21T12:00:00+08:00",
 "query_count": 3,
 "hit_queries": 2,
 "hit_programs": 2,
 "locked_programs": [
  "三体",
  "狂飙"
 ],
 "results": [
  {
   "query": "狂飙",
   "hit": true,
   "programs": [
    {
     "program_name": "狂飙",
     "match": "exact",
     "unlocked": false,
     "platform_count": 5,
     "type_counts": {
      "APP": 1,
      "IPTV": 1,
      "OTT": 1,
      "待分类": 1,
      "有线": 1
     },
     "listings": [
      {
       "listing_id": "496eb4d5-cf26-4b88-8adc-b02bb388c211",
       "platform_label": "XXXX APP",
       "platform_type": "APP",
       "period": "近3个月内",
       "thumb_url": "https://memory.invalid/blur/496eb4d5-cf26-4b88-8adc-b02bb388c211.jpg?ttl=300"
      },
      {
       "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
       "platform_label": "XXXX IPTV",
       "platform_type": "IPTV",
       "period": "近3个月内",
       "thumb_url": "https://memory.invalid/blur/9aedd5ce-154a-49b8-add6-2c3e284f4091.jpg?ttl=300"
      },
      "…"
     ]
    }
   ]
  },
  {
   "query": "三体",
   "hit": true,
   "programs": [
    {
     "program_name": "三体",
     "match": "exact",
     "unlocked": false,
     "platform_count": 5,
     "type_counts": {
      "APP": 1,
      "IPTV": 1,
      "OTT": 1,
      "待分类": 1,
      "有线": 1
     },
     "listings": [
      {
       "listing_id": "ed362134-cffb-476c-8c74-396ab3f80bea",
       "platform_label": "XXXX APP",
       "platform_type": "APP",
       "period": "近1个月内",
       "thumb_url": "https://memory.invalid/blur/ed362134-cffb-476c-8c74-396ab3f80bea.jpg?ttl=300"
      },
      {
 …
```

### GET `/api/v3/searches`

检索记录列表。

- 鉴权：用户 Bearer
- 原型页：U21
- 输入：query：limit（默认 20，≤100）、offset
- 错误码：401 unauthorized

示例输出：

```
HTTP 200
{
 "total": 2,
 "items": [
  {
   "search_id": "64b97dd3-092c-4153-9e12-512f5f5181e0",
   "searched_at": "2026-11-21T12:00:00+08:00",
   "names": [
    "狂飙"
   ],
   "query_count": 1,
   "hit_programs": 1
  },
  {
   "search_id": "b54c7dc6-1898-4456-8a5e-1fd805fc98c2",
   "searched_at": "2026-11-21T12:00:00+08:00",
   "names": [
    "狂飙",
    "三体",
    "…"
   ],
   "query_count": 3,
   "hit_programs": 2
  }
 ]
}
```

### GET `/api/v3/searches/{search_id}`

历史结果（只读）。默认口径下按该检索当时已解锁的节目出真实结果，不含新入库平台，不重复扣豆。historical=true。

- 鉴权：用户 Bearer
- 原型页：U22
- 输入：path：search_id
- 错误码：401；404 not_found

示例输出：

```
HTTP 200
{
 "search_id": "b54c7dc6-1898-4456-8a5e-1fd805fc98c2",
 "searched_at": "2026-11-21T12:00:00+08:00",
 "query_count": 3,
 "hit_queries": 2,
 "hit_programs": 2,
 "results": [
  {
   "query": "狂飙",
   "hit": true,
   "programs": [
    {
     "program_name": "狂飙",
     "match": "exact",
     "unlocked": true,
     "platform_count": 5,
     "type_counts": {
      "APP": 1,
      "IPTV": 1,
      "OTT": 1,
      "待分类": 1,
      "有线": 1
     },
     "listings": [
      {
       "listing_id": "496eb4d5-cf26-4b88-8adc-b02bb388c211",
       "platform_name": "腾讯视频APP",
       "platform_raw": "腾讯视频APP",
       "platform_type": "APP",
       "network_type": "公网",
       "first_seen_on": "2026-10-15",
       "last_seen_on": "2026-10-15",
       "image_url": "https://memory.invalid/shot/496eb4d5-cf26-4b88-8adc-b02bb388c211.jpg?ttl=300",
       "thumb_url": "https://memory.invalid/blur/496eb4d5-cf26-4b88-8adc-b02bb388c211.jpg?ttl=300"
      },
      {
       "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
       "platform_name": "广东移动IPTV",
       "platform_raw": "广东移动IPTV",
       "platform_type": "IPTV",
       "network_type": "专网",
       "first_seen_on": "2026-09-22",
       "last_seen_on": "2026-10-12",
       "image_url": "https://memory.invalid/shot/9aedd5ce-154a-49b8-add6-2c3e284f4091.jpg?ttl=300",
       "thumb_url": "https://memory.invalid/blur/9aedd5ce-154a-49b8-add6-2c3e284f4091.jpg?ttl=300"
      },
      "…"
     ]
    }
   ]
  },
  {
   "query": "三体",
   "hit": true,
   "programs": [
    {
     "program_name": "三体",
     "match": "exact",
     "unlocked": true,
 …
```

### GET `/api/v3/searches/{search_id}/export`

整单下载 xlsx。未解锁的行保持打码，不含图片地址。

- 鉴权：用户 Bearer
- 原型页：U22
- 输入：path：search_id
- 错误码：401；404 not_found

示例输出：

```
HTTP 200
<application/vnd.openxmlformats-officedocument.spreadsheetml.sheet，5587 字节>
```


## 二（片单识别）

律师/版权方提交片单：Excel、粘贴、手填由本服务解析并做库内索引匹配（哈希精确 + 规范化 + 前缀/边界模糊，不线性扫描全库）；截图、PDF 转发独立识别服务（异步任务 + 轮询 + HMAC-SHA256，契约见方案 v3.2 第 6 节）。识别和人工复核免费。确认后返回与 `POST /api/v3/search` 相同的检索结果，之后解锁/来源/取证走现有接口。维权延迟未到期的节目在确认列表里 `no_listing=true`，确认后检索结果为暂无在架记录（`programs` 为空数组）。

- 登录后使用。同一用户同时只能有一个进行中任务（`queued` / `running` / `needs_confirm` / `escalated`），否则 409 `job_in_progress`。
- 未确认任务 24 小时过期（`expired`），过期后可再提交。
- 截图/PDF 需配置 `NADOU_RECOGNIZE_BASE_URL` 与 `NADOU_RECOGNIZE_HMAC_SECRET`；都为空时该路径关闭，返回 503 `recognize_not_configured`，请改用粘贴、手填或 Excel。
- 上传限制：图片 jpg/jpeg/png/webp，单张 10MB，最多 9 张；PDF 20MB、20 页、每次 1 个；xlsx/csv 5MB（不支持旧版 .xls）；节目名最多 200 条、每条 100 字。
- 条目 `verdict`：`一致` / `分歧` / `未识别`。`index_match`：`exact` / `alias` / `normalized` / `fuzzy` / `miss`。`catalog_match`：可见库的 `exact` / `fuzzy` / `miss`。
- 任务 `status`：`queued`、`running`、`needs_confirm`、`escalated`、`confirmed`、`failed`、`cancelled`、`expired`。
- 人工复核：仅当存在 `分歧` 或 `未识别` 条目时可提交，每用户每天最多 3 次；客服审结后任务回到 `needs_confirm`，用户再确认。
- 源文件本机保留 30 天（取消后立即删除），结构化结果保留 90 天。运维命令：`python -m nadou v3-recognize-cleanup [--apply]`。

条目对象（出现在任务详情里）示意：

```
{
  "id": 1,
  "line_no": 1,
  "page": 1,
  "row": 1,
  "raw_text": "庆余年",
  "verdict": "一致",
  "matrix_title": "庆余年 第二季",
  "selected_title": "庆余年 第二季",
  "included": true,
  "index_match": "fuzzy",
  "catalog_match": "exact",
  "catalog_title": "庆余年 第二季",
  "candidates": [{"title": "庆余年 第二季", "match": "fuzzy"}],
  "engine_primary": null,
  "engine_review": null,
  "title_primary": "庆余年 第二季",
  "title_review": "庆余年 第二季",
  "ocr_primary": "庆余年",
  "ocr_review": "庆余年",
  "locations": [{"page": 1, "row": 1}],
  "no_listing": false
}
```

`no_listing=true` 时前端应显示「暂无在架记录」，用户仍可确认（检索结果里该节目 `programs` 为空）。截图/PDF 条目会带识别服务两侧的 `title_*` / `ocr_*`，以及 `locations`（同名去重后的全部页/行；仅一处时也给出）。任务级 `truncated=true` 表示识别服务因 `max_titles`（默认 200）截断了超出部分。

### POST `/api/v3/recognize/jobs`

创建识别任务。支持 JSON 或 multipart。文本/表格当场完成，状态一般为 `needs_confirm`；截图/PDF 先 `queued`/`running`，再轮询 GET。

- 鉴权：用户 Bearer
- 输入（JSON）：`text`（粘贴，可选）、`titles`（手填数组，可选）
- 输入（multipart）：字段 `text`、`titles`（可选），文件字段名 `files`（可多文件；图片/PDF/xlsx/csv）
- 成功：201，任务详情（含 `items`）
- 错误码：409 `job_in_progress`；400 `empty_job` / `too_many_files` / `too_many_titles` / `pdf_too_many_pages` / `unsupported_type`；413 `upload_too_large`；503 `recognize_not_configured`；502 `recognize_unavailable` / `recognize_auth`

示例输入（手填）：

```
{"titles": ["狂飙", "庆余年"]}
```

示例输出（截断）：

```
{
  "id": "…",
  "status": "needs_confirm",
  "source_kind": "text",
  "matrix_version": null,
  "title_count": 2,
  "recognized": 2,
  "unrecognized": 0,
  "conflicts": 0,
  "truncated": false,
  "expires_at": "2026-11-22T12:00:00+08:00",
  "created_at": "2026-11-21T12:00:00+08:00",
  "search_id": null,
  "files": [],
  "items": [ … ]
}
```

`source_kind`：`text` / `xlsx` / `csv` / `image` / `pdf` / `mixed`。截图/PDF 完成识别后会带 `matrix_version`（识别服务矩阵版本）。

### GET `/api/v3/recognize/jobs`

当前用户的任务列表（不含条目明细）。进行中的截图/PDF 任务会顺带向识别服务轮询一次。

- 鉴权：用户 Bearer
- 输入：query：`limit`（1–100，默认 20）、`offset`
- 输出：`{total, items:[任务摘要]}`

### GET `/api/v3/recognize/jobs/{job_id}`

任务详情（含条目）。`queued`/`running` 时向识别服务拉取最新结果。已过期的进行中任务会变为 `expired`。

- 鉴权：用户 Bearer
- 错误码：404 `not_found`

### PATCH `/api/v3/recognize/jobs/{job_id}/items`

修改确认列表：改标准片名或是否纳入本次检索。仅 `needs_confirm` / `escalated`。

- 鉴权：用户 Bearer
- 输入：`{"items":[{"id":1,"selected_title":"狂飙","included":true}]}`
- 错误码：409 `job_not_editable`；404 `not_found`；400 `bad_title`

### POST `/api/v3/recognize/jobs/{job_id}/confirm`

按 `included` 且有效的 `selected_title`（否则 `matrix_title` / `raw_text`）调用现有检索，任务变为 `confirmed`，返回检索结果。之后解锁走 `POST /api/v3/unlock/quote`（带本次 `search_id`）。

- 鉴权：用户 Bearer
- 输入：可选 `{"items":[{"id":1,"selected_title":"狂飙","included":true}]}`，与 PATCH 相同，提交前再改一次
- 输出：`{"job":{…},"search":{…}}`，`search` 与 `POST /api/v3/search` 相同，含 `search_id`
- 错误码：409 `job_not_editable`；400 `nothing_to_confirm`

### POST `/api/v3/recognize/jobs/{job_id}/escalate`

把任务交给人工复核。仅 `needs_confirm`，且至少有一条 `分歧` 或 `未识别`。

- 鉴权：用户 Bearer
- 输入：可选 `{"note":"这行看不清"}`
- 错误码：409 `job_not_editable`；400 `nothing_to_escalate`；429 `escalate_limit`（每天最多 3 次）

### DELETE `/api/v3/recognize/jobs/{job_id}`

取消任务，立即删除源文件；若识别服务侧仍在跑会尝试取消。已确认或已取消的不能再取消。

- 鉴权：用户 Bearer
- 错误码：409 `job_not_editable`；404 `not_found`

## 三、解锁

### POST `/api/v3/unlock/quote`

解锁确认弹层用：按节目计价，返回本次要扣的豆、余额、扣后余额和缺口。不扣豆。

- 鉴权：用户 Bearer
- 原型页：U38 U38b
- 输入：body：programs（节目名数组）
- 错误码：401；409 scope_not_program；422 empty_programs

示例输出：

```
HTTP 200
{
 "scope": "search",
 "items": [
  {
   "program_name": "狂飙",
   "beans": 1
  },
  {
   "program_name": "三体",
   "beans": 1
  }
 ],
 "already_unlocked": [],
 "no_hits": [],
 "unit_beans": 1,
 "bean_price_fen": 1800,
 "total": 2,
 "balance": 30,
 "after": 28,
 "shortfall": 0,
 "permanent": false,
 "search_id": "b54c7dc6-1898-4456-8a5e-1fd805fc98c2"
}
```

### POST `/api/v3/unlock`

确认后扣豆解锁，永久有效。request_id 幂等，重复提交不重复扣。传 expected_total 时与当前报价不一致返回 quote_changed。

- 鉴权：用户 Bearer
- 原型页：U38 U38b U13
- 输入：body：programs、request_id（8–64 位，前端生成）、expected_total（可选，弹层显示的豆数）
- 错误码：401；402 insufficient_beans（带 need / balance / shortfall）；409 quote_changed / request_reused / scope_not_program；422 empty_programs

示例输出：

```
HTTP 200
{
 "order_no": "NU261121120000cfa2de1e",
 "unlocked": [
  "狂飙",
  "三体"
 ],
 "beans": 2,
 "balance": 28,
 "already_unlocked": [],
 "no_hits": [],
 "replayed": false,
 "search_id": "b54c7dc6-1898-4456-8a5e-1fd805fc98c2"
}
```

错误/另一情形示例：

```
HTTP 402
{
 "code": "insufficient_beans",
 "message": "豆不足",
 "need": 2,
 "balance": 0,
 "shortfall": 2
}
```

### GET `/api/v3/unlocks`

解锁记录。

- 鉴权：用户 Bearer
- 原型页：U24
- 输入：query：limit、offset
- 错误码：401 unauthorized

示例输出：

```
HTTP 200
{
 "items": [
  {
   "order_no": "NU261121120000cfa2de1e",
   "kind": "unlock",
   "status": "paid",
   "status_text": "已支付",
   "channel": "beans",
   "beans": 2,
   "amount_fen": 0,
   "items": [
    {
     "program_name": "狂飙",
     "beans": 1
    },
    {
     "program_name": "三体",
     "beans": 1
    }
   ],
   "group_no": null,
   "created_at": "2026-11-21T12:00:00+08:00",
   "paid_at": "2026-11-21T12:00:00+08:00",
   "accepted_at": null,
   "completed_at": "2026-11-21T12:00:00+08:00",
   "refunded_at": null
  }
 ]
}
```

### GET `/api/v3/clues`

线索记录。默认口径只包含各次已解锁检索当时的平台快照，不含之后新入库的平台。

- 鉴权：用户 Bearer
- 原型页：U23
- 输入：query：limit（默认 50，≤200）、offset
- 错误码：401 unauthorized

示例输出：

```
HTTP 200
{
 "items": [
  {
   "program_name": "狂飙",
   "search_id": "b54c7dc6-1898-4456-8a5e-1fd805fc98c2",
   "listing_id": "496eb4d5-cf26-4b88-8adc-b02bb388c211",
   "platform_name": "腾讯视频APP",
   "platform_raw": "腾讯视频APP",
   "platform_type": "APP",
   "network_type": "公网",
   "first_seen_on": "2026-10-15",
   "last_seen_on": "2026-10-15",
   "image_url": "https://memory.invalid/shot/496eb4d5-cf26-4b88-8adc-b02bb388c211.jpg?ttl=300",
   "thumb_url": "https://memory.invalid/blur/496eb4d5-cf26-4b88-8adc-b02bb388c211.jpg?ttl=300"
  },
  {
   "program_name": "狂飙",
   "search_id": "b54c7dc6-1898-4456-8a5e-1fd805fc98c2",
   "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
   "platform_name": "广东移动IPTV",
   "platform_raw": "广东移动IPTV",
   "platform_type": "IPTV",
   "network_type": "专网",
   "first_seen_on": "2026-09-22",
   "last_seen_on": "2026-10-12",
   "image_url": "https://memory.invalid/shot/9aedd5ce-154a-49b8-add6-2c3e284f4091.jpg?ttl=300",
   "thumb_url": "https://memory.invalid/blur/9aedd5ce-154a-49b8-add6-2c3e284f4091.jpg?ttl=300"
  },
  "…"
 ],
 "total": 10
}
```

### GET `/api/v3/listings/{listing_id}`

平台线索详情（截图、命中时间、平台信息、来源/取证可否下单）。未解锁返回 403。

- 鉴权：用户 Bearer
- 原型页：U14
- 输入：path：listing_id
- 错误码：401；403 not_unlocked；404 not_found

示例输出：

```
HTTP 200
{
 "program_name": "狂飙",
 "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
 "platform_name": "广东移动IPTV",
 "platform_raw": "广东移动IPTV",
 "platform_type": "IPTV",
 "network_type": "专网",
 "first_seen_on": "2026-09-22",
 "last_seen_on": "2026-10-12",
 "image_url": "https://memory.invalid/shot/9aedd5ce-154a-49b8-add6-2c3e284f4091.jpg?ttl=300",
 "thumb_url": "https://memory.invalid/blur/9aedd5ce-154a-49b8-add6-2c3e284f4091.jpg?ttl=300",
 "source_order": null,
 "evidence_order": null
}
```

错误/另一情形示例：

```
HTTP 403
{
 "code": "not_unlocked",
 "message": "请先解锁该节目"
}
```

### GET `/api/v3/listings/{listing_id}/image`

图片兜底地址（未配置 COS 时）。variant=blur 登录即可看毛玻璃图；variant=shot 需已解锁。配置 COS 后接口直接返回签名 URL，不走这里。

- 鉴权：用户 Bearer
- 原型页：U06 U13 U14
- 输入：path：listing_id；query：variant=blur|shot
- 错误码：401；403 not_unlocked；404 not_found

示例输出：

```
HTTP 200
<image/jpeg，1723 字节>
```

## 四、豆与充值

### GET `/api/v3/beans`

余额和流水。

- 鉴权：用户 Bearer
- 原型页：U32
- 输入：query：limit、offset
- 错误码：401 unauthorized

示例输出：

```
HTTP 200
{
 "balance": 28,
 "ledger": [
  {
   "id": 2,
   "kind": "unlock",
   "kind_text": "解锁",
   "delta": -2,
   "balance_after": 28,
   "order_no": "NU261121120000cfa2de1e",
   "note": "解锁 狂飙、三体",
   "created_at": "2026-11-21T12:00:00+08:00"
  },
  {
   "id": 1,
   "kind": "adjust",
   "kind_text": "调整",
   "delta": 30,
   "balance_after": 30,
   "order_no": null,
   "note": "doc-admin: 测试加豆",
   "created_at": "2026-11-21T12:00:00+08:00"
  }
 ]
}
```

### GET `/api/v3/recharge/packages`

充值档位（后台可改）和当前收款通道。

- 鉴权：无
- 原型页：U33
- 输入：无
- 错误码：—

示例输出：

```
HTTP 200
{
 "channel": "jsapi",
 "bean_price_fen": 1800,
 "channels": {
  "recharge_channel": "jsapi",
  "recharge_channel_ios": "xpay",
  "recharge_channel_android": "xpay",
  "evidence_channel": "beans",
  "evidence_channel_ios": "beans",
  "evidence_channel_android": "beans",
  "source_channel": "jsapi"
 },
 "packages": [
  {
   "id": "p10",
   "kind": "beans",
   "title": "10 豆",
   "amount_fen": 18000,
   "beans": 10,
   "discount": 1.0
  },
  {
   "id": "p50",
   "kind": "beans",
   "title": "50 豆",
   "amount_fen": 72000,
   "beans": 50,
   "discount": 0.8
  },
  "…"
 ]
}
```

### POST `/api/v3/recharge/orders`

下充值单。必须传 `client_os`（ios / android），通道按系统配置选择（默认 iOS / 安卓均 xpay）。channel=jsapi 返回 wechat_pay（wx.requestPayment 参数）；channel=xpay 返回 virtual_payment（wx.requestVirtualPayment 参数），此时必须带 code。到账以支付回调为准，前端支付完成后可调 /orders/{no}/sync 主动查一次。

- 鉴权：用户 Bearer
- 原型页：U33 U34
- 输入：body：package_id、client_os（必填，ios / android）、request_id（可选，幂等）、code（xpay 时必填，wx.login 新取）
- 错误码：401；403 account_mismatch；409 no_openid；422（缺 client_os 或取值非法为 FastAPI 校验）；422 bad_package / code_required；502 wechat_error；503 pay_not_configured / xpay_item_missing / xpay_unavailable
- 说明：返回：{"order":{…},"wechat_pay":{timeStamp,nonceStr,package,signType,paySign}} 或 {"order":{…},"virtual_payment":{mode,signData,paySig,signature}}

示例输出：

```
HTTP 503
{
 "code": "pay_not_configured",
 "message": "微信支付未配置"
}
```

## 五、来源与取证

### POST `/api/v3/source/quote`

来源报价：每条（节目×平台）10 豆；同一平台勾选 2 个及以上节目整单五折；多平台原价。不扣豆。同一用户已购买过的节目×平台（来源单状态为待处理/已接单/已完成）报价为 0，带 already_purchased=true，不再扣豆。解锁仍按当次检索计费，与是否买过来源无关。

- 鉴权：用户 Bearer
- 原型页：U15 U39 U39b U14
- 输入：body：listing_ids（1–100，须已解锁）
- 错误码：401；403 not_unlocked；422 empty_items / too_many

示例输出：

```
HTTP 200
{
 "unit": "beans",
 "rule": "discount",
 "discount_applied": true,
 "items": [
  {
   "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
   "program_name": "狂飙",
   "platform_name": "广东移动IPTV",
   "platform_type": "IPTV",
   "network_type": "专网",
   "price": 5,
   "list_price": 10,
   "discounted": true
  },
  {
   "listing_id": "4a29f714-7b7f-4f12-9ca0-9453c56eb5c0",
   "program_name": "三体",
   "platform_name": "广东移动IPTV",
   "platform_type": "IPTV",
   "network_type": "专网",
   "price": 5,
   "list_price": 10,
   "discounted": true
  }
 ],
 "total": 10,
 "already_purchased": 0,
 "balance": 28,
 "after": 18,
 "shortfall": 0
}
```

每条还可带 `already_purchased`（布尔）。全部已购时 `rule` 为 `already_purchased`，`total` 为 0。

错误/另一情形示例：

```
HTTP 200
{
 "unit": "beans",
 "rule": "full_multi_platform",
 "discount_applied": false,
 "items": [
  {
   "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
   "program_name": "狂飙",
   "platform_name": "广东移动IPTV",
   "platform_type": "IPTV",
   "network_type": "专网",
   "price": 10,
   "list_price": 10,
   "discounted": false
  },
  {
   "listing_id": "d67ef368-0de9-4fc1-96e7-1225685fa992",
   "program_name": "狂飙",
   "platform_name": "北京歌华有线",
   "platform_type": "有线",
   "network_type": "公网",
   "price": 10,
   "list_price": 10,
   "discounted": false
  }
 ],
 "total": 20,
 "already_purchased": 0,
 "balance": 28,
 "after": 8,
 "shortfall": 0
}
```

### POST `/api/v3/source/orders`

确认后扣豆下来源单，状态待处理。来源订单本身不退款。已购买过的节目×平台不再扣豆、不进入新订单；若本次全部已购，返回 `order: null`、`already_purchased: true`、当前余额，不新建订单。按元计价（source_mode=rmb）时走支付通道（需 client_os）。

- 鉴权：用户 Bearer
- 原型页：U39 U14 U19
- 输入：body：listing_ids、request_id（必填）、expected_total（可选；按未购条目合计核对）、code（按元计价且 xpay 时）
- 错误码：401；402 insufficient_beans；403 not_unlocked；409 quote_changed / request_reused；503 xpay_not_supported

示例输出：

```
HTTP 200
{
 "order": {
  "order_no": "NS2611211200002284fbdd",
  "kind": "source",
  "status": "pending",
  "status_text": "待处理",
  "channel": "beans",
  "beans": 10,
  "amount_fen": 0,
  "items": [
   {
    "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
    "program_name": "狂飙",
    "platform_name": "广东移动IPTV",
    "platform_type": "IPTV",
    "price": 5,
    "list_price": 10,
    "discounted": true
   },
   {
    "listing_id": "4a29f714-7b7f-4f12-9ca0-9453c56eb5c0",
    "program_name": "三体",
    "platform_name": "广东移动IPTV",
    "platform_type": "IPTV",
    "price": 5,
    "list_price": 10,
    "discounted": true
   }
  ],
  "group_no": null,
  "created_at": "2026-11-21T12:00:00+08:00",
  "paid_at": "2026-11-21T12:00:00+08:00",
  "accepted_at": null,
  "completed_at": null,
  "refunded_at": null,
  "deliverable": null
 },
 "balance": 18,
 "replayed": false
}
```

### POST `/api/v3/evidence/orders`

委托取证：默认从豆余额扣除，每条（节目×平台）`evidence_price_beans` 豆（默认 28，后台价格页可改）。必须传 `client_os`（ios / android）；默认全端 `beans`，后台可改回 jsapi / xpay 以兼容旧单。同一平台有处理中的取证单时不能重复下。`request_id` 用作幂等键，重复提交返回同一订单且不重复扣豆。余额不足返回 402 `insufficient_beans`（带 `need` / `balance` / `shortfall`）。超过 `evidence_refund_days`（默认 30 天）仍未交付，或后台「标记未取回」时：豆订单立即退豆并记流水（状态直接变为 `refunded`），存量 jsapi 订单仍走微信原路退款（`refunding` → `refunded`）。自动退款开关 `evidence_auto_refund` 默认关闭（由定时任务 `python -m nadou v3-evidence-timeout --apply` 执行，开关关闭时只列出不退）。

- 鉴权：用户 Bearer
- 原型页：U14 U19
- 输入：body：listing_id、client_os（必填，ios / android）、request_id（可选，扣豆时建议传，作幂等键）、code（仅 xpay 通道必填）
- 错误码：401；402 insufficient_beans（need / balance / shortfall）；403 not_unlocked / account_mismatch；409 duplicate_open_order；422（缺 client_os）；422 code_required；502 wechat_error；503 pay_not_configured / xpay_item_missing

示例输出：

```
HTTP 200
{
 "order": {
  "order_no": "NE261129210000aaaabbbb",
  "kind": "evidence",
  "channel": "beans",
  "status": "pending",
  "beans": 28,
  "amount_fen": 0
 },
 "balance": 12,
 "replayed": false
}
```

余额不足：

```
HTTP 402
{
 "code": "insufficient_beans",
 "message": "豆不足",
 "need": 28,
 "balance": 10,
 "shortfall": 18
}
```

### GET `/api/v3/orders`

订单列表。all / source / evidence / member / gem 列出待支付，已关闭的单不列。会员和灵石的待支付只展示，不能继续支付。

- 鉴权：用户 Bearer
- 原型页：U24 U25 U27 U32
- 输入：query：kind=recharge|unlock|source|evidence（必填）、limit、offset
- 错误码：401；422

示例输出：

```
HTTP 200
{
 "items": [
  {
   "order_no": "NS2611211200002284fbdd",
   "kind": "source",
   "status": "pending",
   "status_text": "待处理",
   "channel": "beans",
   "beans": 10,
   "amount_fen": 0,
   "items": [
    {
     "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
     "program_name": "狂飙",
     "platform_name": "广东移动IPTV",
     "platform_type": "IPTV",
     "price": 5,
     "list_price": 10,
     "discounted": true
    },
    {
     "listing_id": "4a29f714-7b7f-4f12-9ca0-9453c56eb5c0",
     "program_name": "三体",
     "platform_name": "广东移动IPTV",
     "platform_type": "IPTV",
     "price": 5,
     "list_price": 10,
     "discounted": true
    }
   ],
   "group_no": null,
   "created_at": "2026-11-21T12:00:00+08:00",
   "paid_at": "2026-11-21T12:00:00+08:00",
   "accepted_at": null,
   "completed_at": null,
   "refunded_at": null,
   "deliverable": null
  }
 ]
}
```

### GET `/api/v3/orders/{order_no}`

订单详情。已完成时带交付物：百度网盘链接、提取码、PDF 下载地址（签名 URL，或兜底 /pdf）。

- 鉴权：用户 Bearer
- 原型页：U26a U26b U26 U28a U28 U29 U30 U31
- 输入：path：order_no
- 错误码：401；404 not_found

示例输出：

```
HTTP 200
{
 "order_no": "NE2611211200abcd1234",
 "kind": "evidence",
 "status": "done",
 "status_text": "已完成",
 "channel": "jsapi",
 "beans": 0,
 "amount_fen": 50000,
 "items": [
  {
   "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
   "program_name": "狂飙",
   "platform_name": "广东移动IPTV",
   "platform_type": "IPTV",
   "network_type": "专网"
  }
 ],
 "group_no": null,
 "created_at": "2026-11-21T12:00:00+08:00",
 "paid_at": "2026-11-21T12:00:00+08:00",
 "accepted_at": "2026-11-21T12:00:00+08:00",
 "completed_at": "2026-11-21T12:00:00+08:00",
 "refunded_at": null,
 "deliverable": {
  "link": "https://pan.baidu.com/s/1example",
  "code": "ab12",
  "pdf_name": "取证.pdf",
  "pdf_size": 16,
  "pdf_url": "https://memory.invalid/deliver/NE2611211200abcd1234/20261121120000.pdf?ttl=300"
 },
 "refund_reason": null
}
```

### GET `/api/v3/orders/{order_no}/pdf`

PDF 兜底下载（未配置 COS 时）。

- 鉴权：用户 Bearer
- 原型页：U26 U29
- 输入：path：order_no
- 错误码：401；404 not_found

示例输出：

```
application/pdf 文件
```

### POST `/api/v3/orders/{order_no}/sync`

主动查一次支付结果（回调没到时用），已支付则入账/转待处理。

- 鉴权：用户 Bearer
- 原型页：U34 U19
- 输入：path：order_no
- 错误码：401；404；502 wechat_error

示例输出：

```
HTTP 200
{
 "order": {
  "order_no": "NS2611211200002284fbdd",
  "kind": "source",
  "status": "pending",
  "status_text": "待处理",
  "channel": "beans",
  "beans": 10,
  "amount_fen": 0,
  "items": [
   {
    "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
    "program_name": "狂飙",
    "platform_name": "广东移动IPTV",
    "platform_type": "IPTV",
    "price": 5,
    "list_price": 10,
    "discounted": true
   },
   {
    "listing_id": "4a29f714-7b7f-4f12-9ca0-9453c56eb5c0",
    "program_name": "三体",
    "platform_name": "广东移动IPTV",
    "platform_type": "IPTV",
    "price": 5,
    "list_price": 10,
    "discounted": true
   }
  ],
  "group_no": null,
  "created_at": "2026-11-21T12:00:00+08:00",
  "paid_at": "2026-11-21T12:00:00+08:00",
  "accepted_at": null,
  "completed_at": null,
  "refunded_at": null,
  "deliverable": null
 },
 "balance": 18
}
```

### POST `/api/v3/orders/{order_no}/repay`

继续支付同一笔来源或取证订单。不新开订单号，金额和商品与原单相同。`prepay_id` 仍在约 2 小时内则只重签；否则向微信用同一 `out_trade_no` 重新下单。超过 7 天或微信侧已关单时，订单改为已关闭，列表不再显示，本接口返回 409 `order_expired`。同一线索同一种服务已有付款单时返回 409 `already_paid`，文案为「该线索已付款」。同一线索只保留一笔待支付，新下单会关掉旧的待支付单。会员和灵石不能走这个接口。支付成功仍走原来的回调入账；若回调时该线索已有付款单，不入账、不自动退款，记一笔需人工退款。

- 鉴权：用户 Bearer
- 原型页：订单详情
- 输入：path：order_no
- 错误码：401；404 not_found；409 not_repayable / bad_status / already_paid / order_expired / user_paying / no_openid；502 wechat_error

`prepay_id` 仍有效：

```
HTTP 200
{
 "order": {
  "order_no": "NS2611211200002284fbdd",
  "kind": "source",
  "status": "unpaid",
  "status_text": "待支付",
  "amount_fen": 19900,
  "continue_pay": {"payable": true, "reason": null, "message": null}
 },
 "payable": true,
 "reused": true,
 "wechat_pay": {
  "timeStamp": "1700000000",
  "nonceStr": "example",
  "package": "prepay_id=example",
  "signType": "RSA",
  "paySign": "example"
 }
}
```

超过支付时限（订单改为已关闭）：

```
HTTP 409
{
 "code": "order_expired",
 "message": "这笔订单已超过支付时限，请重新下单"
}
```

同一线索已经付过：

```
HTTP 409
{
 "code": "already_paid",
 "message": "该线索已付款"
}
```

## 六、支付回调（微信服务器调用）

### POST `/api/v3/pay/wechat/notify`

JSAPI 支付结果通知。验签解密后按订单号入账，重复通知只处理一次。

- 鉴权：微信支付回调签名
- 原型页：—
- 输入：微信支付 v3 通知报文
- 错误码：400/401 验签失败；400 pay_mismatch

示例输出：

```
{"code":"SUCCESS"}
```

### POST `/api/v3/pay/wechat/refund-notify`

JSAPI 退款结果通知，成功后取证单转已退款。

- 鉴权：微信支付回调签名
- 原型页：—
- 输入：微信支付 v3 退款通知
- 错误码：同上

示例输出：

```
{"code":"SUCCESS"}
```

### GET/POST `/api/v1/xpay/notify`

虚拟支付消息推送（沿用现有地址）。X3 开头的订单由 v3 处理：发货、退款事件；其他转旧逻辑。

- 鉴权：微信消息推送签名
- 原型页：—
- 输入：微信消息推送报文
- 错误码：403 验签失败；409 xpay_mismatch

示例输出：

```
success
```

## 七、后台登录（沿用）

### POST `/api/v1/admin/auth/login`

后台登录，写 HttpOnly Cookie（path=/api/v1/admin），同时返回 token。

- 鉴权：无
- 原型页：A00
- 输入：body：username、password
- 错误码：401 账号或密码错误；429 尝试过多

示例输出：

```
{"token":"…","token_type":"bearer","role":"support","username":"…","expires_at":"…"}
```

### POST `/api/v1/admin/auth/logout`

退出。

- 鉴权：后台登录（support / admin）
- 原型页：A00
- 输入：无
- 错误码：401

示例输出：

```
{"status":"ok"}
```

### GET `/api/v1/admin/auth/me`

当前后台账号。

- 鉴权：后台登录（support / admin）
- 原型页：A00
- 输入：无
- 错误码：401

示例输出：

```
{"id":1,"username":"…","role":"admin"}
```

### GET `/api/v1/admin/audit-logs`

操作日志（沿用）。v3 的写操作都记在这里。

- 鉴权：后台登录（support / admin）
- 原型页：A05
- 输入：query：limit、offset 等（同现有）
- 错误码：401

示例输出：

```
{"items":[…]}
```

## 八、后台：概览与数据入库

### GET `/api/v1/admin/v3/overview`

待处理订单数、对外可见/延迟中记录数、待分类平台数、最近一次入库。

- 鉴权：后台登录（support / admin）
- 原型页：A01 A03
- 输入：无
- 错误码：401

示例输出：

```
HTTP 200
{
 "open_orders": {
  "evidence": 1,
  "source": 1
 },
 "listings_visible": 23,
 "listings_delayed": 5,
 "platforms_unclassified": 1,
 "last_batch": {
  "id": "20261121-120000",
  "source": "片名平台矩阵.csv",
  "status": "success",
  "rows_total": 33,
  "rows_new": 28,
  "rows_updated": 0,
  "rows_rights": 5,
  "rows_excluded": 5,
  "rows_unclassified": 4,
  "excluded_by_reason": {
   "test": 5
  },
  "delay_days": 14,
  "cursor_from": null,
  "cursor_to": "2026-11-01T18:00:00+08:00",
  "started_at": "2026-11-21T12:00:00+08:00",
  "finished_at": "2026-11-21T12:00:00+08:00",
  "error": null
 }
}
```

### GET `/api/v1/admin/v3/ingest/batches`

W3 入库批次：读入、新增、更新、维权命中、排除、待分类、游标。

- 鉴权：后台登录（support / admin）
- 原型页：A03
- 输入：query：limit
- 错误码：401

示例输出：

```
HTTP 200
{
 "items": [
  {
   "id": "20261121-120000",
   "source": "片名平台矩阵.csv",
   "status": "success",
   "rows_total": 33,
   "rows_new": 28,
   "rows_updated": 0,
   "rows_rights": 5,
   "rows_excluded": 5,
   "rows_unclassified": 4,
   "excluded_by_reason": {
    "test": 5
   },
   "delay_days": 14,
   "cursor_from": null,
   "cursor_to": "2026-11-01T18:00:00+08:00",
   "started_at": "2026-11-21T12:00:00+08:00",
   "finished_at": "2026-11-21T12:00:00+08:00",
   "error": null
  }
 ]
}
```

### POST `/api/v1/admin/v3/ingest/matrix`

兜底：手动上传片名平台矩阵 CSV 入库（正常由定时任务从 W3 拉取）。

- 鉴权：后台登录（仅 admin）
- 原型页：A03
- 输入：原始 body：CSV
- 错误码：401；403；413 bad_size；422 bad_matrix

示例输出：

```
HTTP 200
{
 "id": "20261121-120000-d8ff",
 "source": "workbench-upload",
 "status": "success",
 "rows_total": 33,
 "rows_new": 0,
 "rows_updated": 0,
 "rows_rights": 5,
 "rows_excluded": 5,
 "rows_unclassified": 0,
 "excluded_by_reason": {
  "test": 5
 },
 "delay_days": 14,
 "cursor_from": null,
 "cursor_to": null,
 "started_at": "2026-11-21T12:00:00+08:00",
 "finished_at": "2026-11-21T12:00:00+08:00",
 "error": null
}
```

### GET `/api/v1/admin/v3/listings`

入库记录查询（后台可见真实平台）。

- 鉴权：后台登录（support / admin）
- 原型页：A03
- 输入：query：q、platform_type、state=visible|delayed|excluded|no_frame|rights、limit、offset
- 错误码：401；422

示例输出：

```
HTTP 200
{
 "total": 5,
 "items": [
  {
   "id": "056f5a83-c880-45b4-8363-a1a3cd5f079b",
   "program_name": "繁花",
   "program_title": "繁花",
   "platform_raw": "四川移动",
   "platform_name": "四川移动",
   "platform_type": "待分类",
   "platform_type_manual": false,
   "network_type": "公网",
   "task_id": "0000000b",
   "filename": "公网_四川移动_繁花_20261021.mp4",
   "first_seen_on": "2026-10-21T00:00:00+08:00",
   "last_seen_on": "2026-10-21T00:00:00+08:00",
   "rights_hit": true,
   "rights_match": "繁花",
   "status": "published",
   "exclude_reason": null,
   "publish_at": "2026-12-05T12:00:00+08:00",
   "visible": false,
   "has_frame": true,
   "frame_error": null,
   "batch_id": "20261121-120000"
  }
 ]
}
```

### PATCH `/api/v1/admin/v3/listings/{listing_id}`

单条立即发布或排除（如维权片复核完提前放出）。

- 鉴权：后台登录（support / admin）
- 原型页：A03
- 输入：body：status=published|excluded、reason（可选）
- 错误码：401；404

示例输出：

```
HTTP 200
{
 "id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
 "program_name": "狂飙",
 "program_title": "狂飙",
 "platform_raw": "广东移动IPTV",
 "platform_name": "广东移动IPTV",
 "platform_type": "IPTV",
 "platform_type_manual": false,
 "network_type": "专网",
 "task_id": "00000001",
 "filename": "专网_广东移动IPTV_狂飙_20261012.mp4",
 "first_seen_on": "2026-09-22T00:00:00+08:00",
 "last_seen_on": "2026-10-12T00:00:00+08:00",
 "rights_hit": false,
 "rights_match": null,
 "status": "published",
 "exclude_reason": null,
 "publish_at": "2026-11-21T12:00:00+08:00",
 "visible": true,
 "has_frame": true,
 "frame_error": null,
 "batch_id": "20261121-120000"
}
```

### GET `/api/v1/admin/v3/platforms`

平台原始名及归类，可筛“待分类”。

- 鉴权：后台登录（support / admin）
- 原型页：A03
- 输入：query：platform_type
- 错误码：401

示例输出：

```
HTTP 200
{
 "types": [
  "有线",
  "IPTV",
  "…"
 ],
 "items": [
  {
   "platform_raw": "四川移动",
   "platform_type": "待分类",
   "manual": false,
   "listings": 4
  }
 ]
}
```

### PUT `/api/v1/admin/v3/platforms/{platform_raw}`

人工归类平台类型，立即作用到该平台全部记录；传 null 取消人工归类。

- 鉴权：后台登录（support / admin）
- 原型页：A03
- 输入：path：平台原始名；body：platform_type（有线/IPTV/OTT/APP/小程序 或 null）
- 错误码：401；422 bad_type

示例输出：

```
HTTP 200
{
 "platform_raw": "四川移动",
 "platform_type": "IPTV",
 "listings": 4
}
```

### GET `/api/v1/admin/v3/rights`

维权片单现状（写法数、正名数、版本）。

- 鉴权：后台登录（support / admin）
- 原型页：A03
- 输入：无
- 错误码：401

示例输出：

```
HTTP 200
{
 "spellings": 1,
 "titles": 1,
 "version": "doc"
}
```

### POST `/api/v1/admin/v3/rights`

上传维权片单（整表替换）或片名写法对照表，上传后对未发布记录重新比对。

- 鉴权：后台登录（仅 admin）
- 原型页：A03
- 输入：query：kind=titles|alias_map；原始 body：CSV/XLSX（列：正名、别名、又名、英文名）或 JSON 对照表
- 错误码：401；403；413；422 bad_rights

示例输出：

```
HTTP 200
{
 "spellings": 2,
 "rechecked": 0
}
```


## 八（片单复核）

后台页面：`/admin/v3` 侧栏「片单复核」。support / admin 均可领取、备注、审结。审结后任务回到 `needs_confirm`，由用户确认后再检索。

### GET `/api/v1/admin/v3/recognize/jobs`

- 鉴权：后台登录（support / admin）
- 输入：query：`status`（默认 `escalated`；`all` 表示不限）、`q`（任务 ID / 用户 ID / 领取人）、`limit`（默认 50）、`offset`
- 输出：`{total, items:[任务摘要，含 user_id]}`

### GET `/api/v1/admin/v3/recognize/jobs/{job_id}`

详情，含 `items` 与 `reviews`（escalate / claim / note / resolve 轨迹）。

- 鉴权：后台登录（support / admin）
- 错误码：404 `not_found`

### POST `/api/v1/admin/v3/recognize/jobs/{job_id}/claim`

领取待复核任务。已被他人领取则 409 `already_claimed`。只能领取 `escalated`。

- 鉴权：后台登录（support / admin）

### POST `/api/v1/admin/v3/recognize/jobs/{job_id}/resolve`

填写标准片名并审结，任务回到 `needs_confirm`。

- 鉴权：后台登录（support / admin）
- 输入：`{"items":[{"id":1,"selected_title":"狂飙","included":true}],"note":"已改"}`
- 错误码：409 `job_not_editable`；404 `not_found`

### POST `/api/v1/admin/v3/recognize/jobs/{job_id}/note`

只记一条备注，不改状态。

- 鉴权：后台登录（support / admin）
- 输入：`{"note":"看起来是狂飙"}`（沿用订单备注字段，最长 500 字）

识别服务对接（给联调用，不是小程序接口；契约以方案 v3.2 第 6 节为准）：

- 基址 `{NADOU_RECOGNIZE_BASE_URL}`（生产为 `https://recognize.youroem.cn`）。配置项与 HMAC 密钥默认空，功能关闭；不要把真实密钥写入仓库。
- `POST /internal/recognize/jobs`：multipart，表单字段 `type=image|pdf`、`max_titles`（默认 200），文件部件名 `file`。成功 202 `{job_id, status:"queued"}`。超出 `max_titles` 时截断，结果带 `truncated=true`。`callback_url` 暂不实现，一律靠轮询。并发满时接受后排队，不返回 429。
- `GET /internal/recognize/jobs/{job_id}`：任务状态 `queued` / `running` / `succeeded` / `failed` / `cancelled`。成功条目字段为 `title`、`title_primary`、`title_review`、`ocr_primary`、`ocr_review`、`status`（一致/分歧/未识别）、`location{page,row}`；同名去重时另有 `locations:[{page,row},...]`（已定）。整单带 `matrix_version`。
- `DELETE /internal/recognize/jobs/{job_id}` 取消。`GET /internal/recognize/matrix` 返回 `{matrix_version, title_count, loaded_at}`（`matrix_version` 为 ISO 8601、+08:00，取值来自 COS 对象最后修改时间）。`GET /healthz`。
- 错误码：`bad_file` / `unsupported_type` 在建任务时返回 400；`unauthorized`；`not_found`；`too_many_pages` 建任务时 400；`matrix_unavailable` 为 503。`too_many_titles` 不报错，超出 `max_titles` 时截断并带 `truncated=true`。`queue_full` 实际上线不返回，并发满时接受后排队。`timeout` / `model_error` 走任务级 `status=failed`，错误在 `error` 字段；超时时已识别条目随错误一并返回。超时：单页 20 秒，整单 120 秒；我方在 120 秒后仍无终态则取消并按失败处理（若已有部分条目则入库并带 `error_code=timeout`）。
- 签名：HMAC-SHA256。`digest = SHA256(body)`，`canonical = "{timestamp}\n{nonce}\n{METHOD}\n{path}\n{digest}"`，`signature = HMAC-SHA256(secret, canonical)`（均为 hex）。`path`：无 query 时为纯路径、不带尾部 `?`（例如 `/internal/recognize/jobs/{id}`）；有 query 时为 `/path?x=1`。
- 请求头：`X-Recognize-Timestamp`（unix 秒）、`X-Recognize-Nonce`、`X-Recognize-Signature`。时间窗 5 分钟，nonce 不可复用。
- 字段映射：识别服务的 `status` → 我方 `verdict`，`title` → `matrix_title`，`ocr_primary`（否则 `ocr_review`）→ `raw_text`，`location` → `page`/`row`。`locations` 与两侧 title/OCR 原样入库，并在用户/复核接口返回。用户接口字段名仍用 `raw_text` / `verdict` / `matrix_title`。混传图片和 PDF 时我方拆成两次 POST（`type=image` 与 `type=pdf`），`provider_job_id` 以逗号拼接。

## 九、后台：配置

### GET `/api/v1/admin/v3/data-overview`

「数据说明」模块的实时数字。鉴权 support 及以上。进程内缓存 5 分钟，`?refresh=true` 跳过缓存。

返回字段：`generated_at`、`data_updated_to`（YYYY-MM-DD）、`detect_since`、`listings_visible`（在架可见记录）、`listings_delayed`（维权延迟中）、`listings_with_frame`、`programs`、`platforms`、`tasks`、`by_type`（有线 / IPTV / OTT / APP / 小程序 / 待分类 → 条数）、`rights_titles`（维权片单部数）、`last_import`（最近成功批次 id / finished_at / rows_new / rows_updated）、`import_schedule`、`delay_days`、`rights_action`、`pricing`（解锁、来源、取证、豆价和各端通道）、`recognize`（service_configured / jobs_total / jobs_escalated / jobs_confirmed）。

### POST `/api/v1/admin/v3/support/qr`

上传企业微信二维码。admin。请求体为图片原始字节（PNG / JPG，≤2MB），Content-Type 可选，按文件头判断。存私有桶 `support/wecom-qr-<sha256前16位>.<ext>`，写入配置 `support.wecom_qr_key` 并记审计（action=upload_qr）。

- 错误码：413 bad_size；415 bad_type；403 非 admin

### DELETE `/api/v1/admin/v3/support/qr`

停止显示二维码：把 `wecom_qr_key` 置空并记审计（action=clear_qr）。桶里的图片不删。admin。

### GET `/api/v1/admin/v3/support/qr-preview`

后台预览当前二维码（图片字节）。support 及以上。未配置时 404。


### GET `/api/v1/admin/v3/config/{key}`

读配置。key=pricing（价格、通道、档位）、data（延迟天数、维权处理方式、截图要求、签名时效、毛玻璃参数）或 support（客服设置：wecom_qr_key、wecom_qr_note、wechat_kf_enabled、wechat_kf_corp_id、wechat_kf_url、work_hours、reply_note、faq）。support 的 PUT 校验：文本 ≤300 字；wechat_kf_url 必须是 https://work.weixin.qq.com/ 开头，且与 wechat_kf_corp_id 同时填或同时空；wecom_qr_key 只能经上传接口写入；faq 最多 20 条，每条 {q ≤100 字, a ≤500 字}。

- 鉴权：后台登录（support / admin）
- 原型页：A02 A03
- 输入：path：key
- 错误码：401；404

示例输出：

```
HTTP 200
{
 "key": "data",
 "value": {
  "delay_days": 14,
  "rights_action": "delay",
  "require_frame": true,
  "signed_url_ttl": 300,
  "blur_radius": 8,
  "blur_width": 360,
  "fuzzy_min_len": 2,
  "fuzzy_limit": 5,
  "history_days": 365,
  "network_fallback": {
   "专网": "IPTV"
  },
  "platform_rules": [
   [
    "小程序",
    [
     "小程序"
    ]
   ],
   [
    "APP",
    [
     "app",
     "客户端",
     "…"
    ]
   ],
   "…"
  ]
 },
 "history": []
}
```

### PUT `/api/v1/admin/v3/config/{key}`

改配置，只传要改的字段，校验后整体保存并记日志。

- 鉴权：后台登录（仅 admin）
- 原型页：A02 A03
- 输入：body：changes（对象）
- 错误码：401；403；422 bad_config

示例输出：

```
HTTP 200
{
 "key": "pricing",
 "value": {
  "bean_price_fen": 1800,
  "unlock_scope": "search",
  "unlock_beans": 1,
  "unlock_days": null,
  "source_mode": "beans",
  "source_beans": 10,
  "source_fen": 20000,
  "source_discount_rate": 0.5,
  "source_discount_min_programs": 2,
  "evidence_fen": 50000,
  "evidence_fen_by_network": {},
  "evidence_price_beans": 28,
  "evidence_refund_days": 30,
  "evidence_auto_refund": false,
  "evidence_xpay_product_id": "",
  "recharge_channel": "jsapi",
  "recharge_channel_ios": "xpay",
  "recharge_channel_android": "xpay",
  "evidence_channel": "beans",
  "evidence_channel_ios": "beans",
  "evidence_channel_android": "beans",
  "source_channel": "jsapi",
  "membership_enabled": false,
  "packages": [
   {
    "id": "p10",
    "kind": "beans",
    "beans": 10,
    "amount_fen": 18000,
    "title": "10 豆"
   },
   {
    "id": "p50",
    "kind": "beans",
    "beans": 50,
    "amount_fen": 72000,
    "title": "50 豆"
   },
   "…"
  ]
 }
}
```

错误/另一情形示例：

```
HTTP 422
{
 "code": "bad_config",
 "message": "unlock_scope 只能是 search / permanent / pass / free"
}
```

## 十、后台：订单

### GET `/api/v1/admin/v3/orders`

订单列表。

- 鉴权：后台登录（support / admin）
- 原型页：A01
- 输入：query：kind（必填）、status、q（订单号/用户/节目）、limit、offset
- 错误码：401；422

示例输出：

```
HTTP 200
{
 "total": 1,
 "items": [
  {
   "order_no": "NE2611211200abcd1234",
   "kind": "evidence",
   "status": "pending",
   "status_text": "待处理",
   "channel": "jsapi",
   "beans": 0,
   "amount_fen": 50000,
   "items": [
    {
     "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
     "program_name": "狂飙",
     "platform_name": "广东移动IPTV",
     "platform_type": "IPTV",
     "network_type": "专网"
    }
   ],
   "group_no": null,
   "created_at": "2026-11-21T12:00:00+08:00",
   "paid_at": "2026-11-21T12:00:00+08:00",
   "accepted_at": null,
   "completed_at": null,
   "refunded_at": null,
   "deliverable": {
    "link": null,
    "code": null,
    "pdf_name": null,
    "pdf_size": null,
    "pdf_url": null
   },
   "refund_reason": null,
   "user_id": "9f1c2a4e-0000-4000-8000-000000000001",
   "staff_note": null,
   "price_snapshot": null,
   "wx_transaction_id": "4200000000202611210000",
   "refund_no": null,
   "request_id": null,
   "prepay_id": false
  }
 ]
}
```

### GET `/api/v1/admin/v3/orders/export`

导出 CSV（同列表筛选条件）。

- 鉴权：后台登录（support / admin）
- 原型页：A01
- 输入：同上
- 错误码：401

示例输出：

```
HTTP 200
<text/csv; charset=utf-8，359 字节>
```

### GET `/api/v1/admin/v3/orders/evidence-expiring`

列出即将超时和已超时仍未交付的取证订单（状态待处理/已接单）。截止时间为支付时间（无则下单时间）加上 `evidence_refund_days`（默认 30 天）。定时任务自动退款的开关 `evidence_auto_refund` 默认关闭，本接口只列出，不发起退款。

- 鉴权：后台登录（support / admin）
- 原型页：A01
- 输入：query：within_days（默认 7，0–90；即将超时的提前天数）
- 错误码：401

示例输出：

```
HTTP 200
{
 "evidence_refund_days": 30,
 "evidence_auto_refund": false,
 "within_days": 7,
 "soon": [
  {
   "order_no": "NE261121120000aaaaaaaaaa",
   "status": "pending",
   "deadline_at": "2026-12-21T12:00:00+08:00",
   "overdue": false
  }
 ],
 "overdue": []
}
```

### GET `/api/v1/admin/v3/orders/{order_no}`


订单详情（含用户、交付物、退款信息、备注）。

- 鉴权：后台登录（support / admin）
- 原型页：A01
- 输入：path：order_no
- 错误码：401；404

示例输出：

```
HTTP 200
{
 "order_no": "NE2611211200abcd1234",
 "kind": "evidence",
 "status": "pending",
 "status_text": "待处理",
 "channel": "jsapi",
 "beans": 0,
 "amount_fen": 50000,
 "items": [
  {
   "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
   "program_name": "狂飙",
   "platform_name": "广东移动IPTV",
   "platform_type": "IPTV",
   "network_type": "专网"
  }
 ],
 "group_no": null,
 "created_at": "2026-11-21T12:00:00+08:00",
 "paid_at": "2026-11-21T12:00:00+08:00",
 "accepted_at": null,
 "completed_at": null,
 "refunded_at": null,
 "deliverable": {
  "link": null,
  "code": null,
  "pdf_name": null,
  "pdf_size": null,
  "pdf_url": null
 },
 "refund_reason": null,
 "user_id": "9f1c2a4e-0000-4000-8000-000000000001",
 "staff_note": null,
 "price_snapshot": null,
 "wx_transaction_id": "4200000000202611210000",
 "refund_no": null,
 "request_id": null,
 "prepay_id": false,
 "user": {
  "id": "9f1c2a4e-0000-4000-8000-000000000001",
  "display_name": "用户A",
  "phone": null
 }
}
```

### POST `/api/v1/admin/v3/orders/{order_no}/accept`

接单：待处理 → 已接单。

- 鉴权：后台登录（support / admin）
- 原型页：A01
- 输入：无
- 错误码：401；404；409 bad_status

示例输出：

```
HTTP 200
{
 "order_no": "NE2611211200abcd1234",
 "kind": "evidence",
 "status": "accepted",
 "status_text": "已接单",
 "channel": "jsapi",
 "beans": 0,
 "amount_fen": 50000,
 "items": [
  {
   "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
   "program_name": "狂飙",
   "platform_name": "广东移动IPTV",
   "platform_type": "IPTV",
   "network_type": "专网"
  }
 ],
 "group_no": null,
 "created_at": "2026-11-21T12:00:00+08:00",
 "paid_at": "2026-11-21T12:00:00+08:00",
 "accepted_at": "2026-11-21T12:00:00+08:00",
 "completed_at": null,
 "refunded_at": null,
 "deliverable": {
  "link": null,
  "code": null,
  "pdf_name": null,
  "pdf_size": null,
  "pdf_url": null
 },
 "refund_reason": null,
 "user_id": "9f1c2a4e-0000-4000-8000-000000000001",
 "staff_note": null,
 "price_snapshot": null,
 "wx_transaction_id": "4200000000202611210000",
 "refund_no": null,
 "request_id": null,
 "prepay_id": false
}
```

### PUT `/api/v1/admin/v3/orders/{order_no}/deliverable`

填百度网盘链接和提取码。

- 鉴权：后台登录（support / admin）
- 原型页：A01
- 输入：body：link（http/https）、code
- 错误码：401；404；409 bad_status；422

示例输出：

```
HTTP 200
{
 "order_no": "NE2611211200abcd1234",
 "kind": "evidence",
 "status": "accepted",
 "status_text": "已接单",
 "channel": "jsapi",
 "beans": 0,
 "amount_fen": 50000,
 "items": [
  {
   "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
   "program_name": "狂飙",
   "platform_name": "广东移动IPTV",
   "platform_type": "IPTV",
   "network_type": "专网"
  }
 ],
 "group_no": null,
 "created_at": "2026-11-21T12:00:00+08:00",
 "paid_at": "2026-11-21T12:00:00+08:00",
 "accepted_at": "2026-11-21T12:00:00+08:00",
 "completed_at": null,
 "refunded_at": null,
 "deliverable": {
  "link": "https://pan.baidu.com/s/1example",
  "code": "ab12",
  "pdf_name": null,
  "pdf_size": null,
  "pdf_url": null
 },
 "refund_reason": null,
 "user_id": "9f1c2a4e-0000-4000-8000-000000000001",
 "staff_note": null,
 "price_snapshot": null,
 "wx_transaction_id": "4200000000202611210000",
 "refund_no": null,
 "request_id": null,
 "prepay_id": false
}
```

### PUT `/api/v1/admin/v3/orders/{order_no}/pdf`

上传 PDF，原始 body，文件名放 X-Filename（URL 编码）。

- 鉴权：后台登录（support / admin）
- 原型页：A01
- 输入：原始 body：PDF（≤20MB）
- 错误码：401；404；409 bad_status；422 bad_pdf

示例输出：

```
HTTP 200
{
 "order_no": "NE2611211200abcd1234",
 "kind": "evidence",
 "status": "accepted",
 "status_text": "已接单",
 "channel": "jsapi",
 "beans": 0,
 "amount_fen": 50000,
 "items": [
  {
   "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
   "program_name": "狂飙",
   "platform_name": "广东移动IPTV",
   "platform_type": "IPTV",
   "network_type": "专网"
  }
 ],
 "group_no": null,
 "created_at": "2026-11-21T12:00:00+08:00",
 "paid_at": "2026-11-21T12:00:00+08:00",
 "accepted_at": "2026-11-21T12:00:00+08:00",
 "completed_at": null,
 "refunded_at": null,
 "deliverable": {
  "link": "https://pan.baidu.com/s/1example",
  "code": "ab12",
  "pdf_name": "取证.pdf",
  "pdf_size": 16,
  "pdf_url": null
 },
 "refund_reason": null,
 "user_id": "9f1c2a4e-0000-4000-8000-000000000001",
 "staff_note": null,
 "price_snapshot": null,
 "wx_transaction_id": "4200000000202611210000",
 "refund_no": null,
 "request_id": null,
 "prepay_id": false
}
```

### POST `/api/v1/admin/v3/orders/{order_no}/complete`

完成：链接、提取码、PDF 三样齐了才能点。完成后用户端可见交付物。

- 鉴权：后台登录（support / admin）
- 原型页：A01
- 输入：无
- 错误码：401；404；409 bad_status / deliverable_missing

示例输出：

```
HTTP 200
{
 "order_no": "NE2611211200abcd1234",
 "kind": "evidence",
 "status": "done",
 "status_text": "已完成",
 "channel": "jsapi",
 "beans": 0,
 "amount_fen": 50000,
 "items": [
  {
   "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
   "program_name": "狂飙",
   "platform_name": "广东移动IPTV",
   "platform_type": "IPTV",
   "network_type": "专网"
  }
 ],
 "group_no": null,
 "created_at": "2026-11-21T12:00:00+08:00",
 "paid_at": "2026-11-21T12:00:00+08:00",
 "accepted_at": "2026-11-21T12:00:00+08:00",
 "completed_at": "2026-11-21T12:00:00+08:00",
 "refunded_at": null,
 "deliverable": {
  "link": "https://pan.baidu.com/s/1example",
  "code": "ab12",
  "pdf_name": "取证.pdf",
  "pdf_size": 16,
  "pdf_url": null
 },
 "refund_reason": null,
 "user_id": "9f1c2a4e-0000-4000-8000-000000000001",
 "staff_note": null,
 "price_snapshot": null,
 "wx_transaction_id": "4200000000202611210000",
 "refund_no": null,
 "request_id": null,
 "prepay_id": false
}
```

错误/另一情形示例：

```
HTTP 409
{
 "code": "deliverable_missing",
 "message": "请先填写网盘链接、提取码并上传 PDF"
}
```

### POST `/api/v1/admin/v3/orders/{order_no}/not-retrieved`

取证未取回 → 原路退款。JSAPI 直接发起退款；xpay 需客服在小程序后台退款，回调到达后自动转已退款。

- 鉴权：后台登录（support / admin）
- 原型页：A01
- 输入：body：reason、confirm=true（二次确认）
- 错误码：401；404；409 not_refundable / bad_status；422 confirm_required；502 wechat_error

示例输出：

```
HTTP 422
{
 "code": "confirm_required",
 "message": "需要二次确认（confirm=true）"
}
```

### POST `/api/v1/admin/v3/orders/{order_no}/refund-sync`

查一次 JSAPI 退款结果。

- 鉴权：后台登录（support / admin）
- 原型页：A01
- 输入：无
- 错误码：401；404；409 bad_status；502

示例输出：

```
订单对象
```

### PUT `/api/v1/admin/v3/orders/{order_no}/note`

客服备注。

- 鉴权：后台登录（support / admin）
- 原型页：A01
- 输入：body：note（≤500）
- 错误码：401；404

示例输出：

```
HTTP 200
{
 "order_no": "NE2611211200abcd1234",
 "kind": "evidence",
 "status": "done",
 "status_text": "已完成",
 "channel": "jsapi",
 "beans": 0,
 "amount_fen": 50000,
 "items": [
  {
   "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
   "program_name": "狂飙",
   "platform_name": "广东移动IPTV",
   "platform_type": "IPTV",
   "network_type": "专网"
  }
 ],
 "group_no": null,
 "created_at": "2026-11-21T12:00:00+08:00",
 "paid_at": "2026-11-21T12:00:00+08:00",
 "accepted_at": "2026-11-21T12:00:00+08:00",
 "completed_at": "2026-11-21T12:00:00+08:00",
 "refunded_at": null,
 "deliverable": {
  "link": "https://pan.baidu.com/s/1example",
  "code": "ab12",
  "pdf_name": "取证.pdf",
  "pdf_size": 16,
  "pdf_url": null
 },
 "refund_reason": null,
 "user_id": "9f1c2a4e-0000-4000-8000-000000000001",
 "staff_note": "已电话确认",
 "price_snapshot": null,
 "wx_transaction_id": "4200000000202611210000",
 "refund_no": null,
 "request_id": null,
 "prepay_id": false
}
```

## 十一、后台：用户

### GET `/api/v1/admin/v3/users`

用户列表（含豆余额）。

- 鉴权：后台登录（support / admin）
- 原型页：A04
- 输入：query：q（ID/昵称/手机）、limit、offset
- 错误码：401

示例输出：

```
HTTP 200
{
 "total": 1,
 "items": [
  {
   "id": "9f1c2a4e-0000-4000-8000-000000000001",
   "display_name": "用户A",
   "phone": null,
   "created_at": "2026-11-21T12:00:00+08:00",
   "banned": false,
   "balance": 18
  }
 ]
}
```

### GET `/api/v1/admin/v3/users/{user_id}`

用户详情：余额、流水、订单。

- 鉴权：后台登录（support / admin）
- 原型页：A04
- 输入：path：user_id
- 错误码：401；404

示例输出：

```
HTTP 200
{
 "id": "9f1c2a4e-0000-4000-8000-000000000001",
 "display_name": "用户A",
 "phone": null,
 "created_at": "2026-11-21T12:00:00+08:00",
 "balance": 18,
 "ledger": [
  {
   "id": 3,
   "kind": "source",
   "kind_text": "获取来源",
   "delta": -10,
   "balance_after": 18,
   "order_no": "NS2611211200002284fbdd",
   "note": "获取来源 2 条",
   "created_at": "2026-11-21T12:00:00+08:00"
  },
  {
   "id": 2,
   "kind": "unlock",
   "kind_text": "解锁",
   "delta": -2,
   "balance_after": 28,
   "order_no": "NU261121120000cfa2de1e",
   "note": "解锁 狂飙、三体",
   "created_at": "2026-11-21T12:00:00+08:00"
  },
  "…"
 ],
 "orders": [
  {
   "order_no": "NE2611211200abcd1234",
   "kind": "evidence",
   "status": "done",
   "status_text": "已完成",
   "channel": "jsapi",
   "beans": 0,
   "amount_fen": 50000,
   "items": [
    {
     "listing_id": "9aedd5ce-154a-49b8-add6-2c3e284f4091",
     "program_name": "狂飙",
     "platform_name": "广东移动IPTV",
     "platform_type": "IPTV",
     "network_type": "专网"
    }
   ],
   "group_no": null,
   "created_at": "2026-11-21T12:00:00+08:00",
   "paid_at": "2026-11-21T12:00:00+08:00",
   "accepted_at": "2026-11-21T12:00:00+08:00",
   "completed_at": "2026-11-21T12:00:00+08:00",
   "refunded_at": null,
   "deliverable": {
    "link": "https://pan.baidu.com/s/1example",
    "code": "ab12",
    "pdf_name": "取证.pdf",
    "pdf_size": 16,
    "pdf_url": null
   },
   "refund_reason": null,
   "user_id": "9f1c2a4e-0000-4000-8000-000000000001",
   "staff_note": "已电话确认",
   "price_snapshot": null,
   "wx_transaction_id": "4200000000202611210000",
   "refund_no": null,
 …
```

### POST `/api/v1/admin/v3/users/{user_id}/adjust`

人工加减豆，必须写原因，request_id 幂等，记日志。

- 鉴权：后台登录（仅 admin）
- 原型页：A04
- 输入：body：delta（-10000–10000，非 0）、note（≥2 字）、request_id
- 错误码：401；403；402 insufficient_beans（扣成负数时）；404；422 zero

示例输出：

```
HTTP 200
{
 "balance": 30,
 "entry": {
  "id": 1,
  "kind": "adjust",
  "kind_text": "调整",
  "delta": 30,
  "balance_after": 30,
  "order_no": null,
  "note": "doc-admin: 测试加豆",
  "created_at": "2026-11-21T12:00:00+08:00"
 }
}
```

### GET `/api/v1/admin/v3/users/{user_id}/bean-refund`

豆余额退款预览：按充值单 FIFO 实付价计算可退金额（已花费的豆从最早充值批次扣掉）。无充值批次的赠送/调整豆按当前 `bean_price_fen` 计价。只预览，不扣豆。

- 鉴权：后台登录（仅 admin）
- 原型页：A04
- 输入：query：beans（可选；缺省为当前可退全部）
- 错误码：401；403；404；422 exceeds_balance / bad_beans

示例输出：

```
HTTP 200
{
 "balance": 40,
 "refundable_beans": 40,
 "beans": 40,
 "amount_fen": 57600,
 "bean_price_fen": 1800,
 "lots": [
  {
   "order_no": "NR261121120000aaaaaaaaaa",
   "beans": 40,
   "amount_fen": 57600
  }
 ]
}
```

### POST `/api/v1/admin/v3/users/{user_id}/bean-refund`

后台手动退豆，必须二次确认，按预览的实付价记账并写审计日志。本接口只扣豆、记金额，不自动向微信发起退款（需财务按日志原路处理）。

- 鉴权：后台登录（仅 admin）
- 原型页：A04
- 输入：body：beans（≥1）、expected_fen（须与当前预览一致）、confirm（必须为 true）、request_id、note（≥2 字）
- 错误码：401；403；404；409 quote_changed；422 confirm_required / bad_beans / exceeds_balance

示例输出：

```
HTTP 200
{
 "balance": 0,
 "beans": 40,
 "amount_fen": 57600,
 "confirmed": true,
 "entry": {
  "kind": "refund",
  "kind_text": "退款",
  "delta": -40,
  "balance_after": 0,
  "note": "v3-admin: 退 40 豆 / 57600 分。用户申请"
 }
}
```

## 错误码汇总

| code | HTTP | 含义 |
|---|---|---|
| unauthorized | 401 | 未登录或登录过期 |
| insufficient_beans | 402 | 豆不足，带 need / balance / shortfall |
| not_unlocked | 403 | 节目未解锁 |
| account_mismatch | 403 | wx.login 的账号与当前登录用户不一致 |
| not_found | 404 | 记录不存在或不属于当前用户 |
| quote_changed | 409 | 价格或可解锁内容变了，需重新确认 |
| request_reused | 409 | request_id 被别的操作用过 |
| duplicate_open_order | 409 | 已有处理中的同类订单 |
| bad_status | 409 | 当前状态不允许该操作 |
| deliverable_missing | 409 | 交付物不全，不能完成 |
| not_refundable | 409 | 只有取证订单可退款 |
| scope_not_program | 409 | 当前解锁口径不是按节目 |
| no_openid | 409 | 用户缺 openid |
| xpay_mismatch | 409 | 虚拟支付回调与订单不符 |
| bad_size | 413 | 文件为空或过大 |
| empty_query / empty_programs / empty_items / too_many | 422 | 参数为空或超量 |
| bad_file / bad_matrix / bad_rights / bad_pdf / bad_type / bad_package / bad_config | 422 | 上传或配置内容不合格 |
| code_required | 422 | xpay 下单缺 wx.login code |
| confirm_required | 422 | 需要二次确认 |
| exceeds_balance | 422 | 退豆数超过当前余额 |
| bad_beans | 422 | 退豆数非法 |
| zero | 422 | 调整数为 0 |
| wechat_error | 502 | 微信支付接口失败，带 wechat_code |
| pay_not_configured | 503 | JSAPI 商户未配置 |
| xpay_item_missing / xpay_unavailable | 503 | 虚拟支付道具或密钥未配置 |
| xpay_not_supported | 503 | 按元计价的来源单暂不支持 xpay |
