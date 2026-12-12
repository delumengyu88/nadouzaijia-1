# 邀请好友充值送灵石 + 协议管理（4.0.10）

迁移 `20261213_0046`（接在 0045 后面）。无新增依赖、无新增环境变量。

## 邀请好友充值送灵石

* 小程序「我的」→「邀请好友得灵石」。分享卡片路径 `…?inviter=SENH…`；`app.js` 记下，第一次登录时随
  `POST /api/v1/auth/wechat/login` 的 `inviter_uid`（也认 `invite_code`）交给服务端。
* 只在这次登录**新建账号**时绑定；老用户不补绑；不能邀请自己（库里有 `inviter_id <> invitee_id` 约束）；
  绑定后不可改（`v3_invite_relations.invitee_id` 唯一）。登录绝不会因为邀请码失败。
  `POST /api/v3/invite/bind` 只给「注册 30 分钟内、没付过款、还没绑定」的账号兜底。
* 触发：被邀请人**第一笔充值订单**（买灵石或买会员）付款成功时（`orders.fulfil`）。获取来源、委托取证不触发，
  也不占用「首次」。这一笔没发（开关关着、低于门槛）后面的订单不补发。
* 奖励：邀请人的**赠送灵石**，流水备注「邀请好友首充奖励」（不能退、不能再送）。
  `v3_invite_rewards.invitee_id` 唯一 + 流水 `request_id = invite-reward:<被邀请人>`，重放不会重复发。
  奖励失败不影响支付成功（嵌套事务里做，异常只记日志）。
* 配置（`v3_config` key = `invite`，后台「邀请奖励 → 奖励设置」，只有管理员能改，记审计）：
  `enabled`（默认关）、`reward_mode`（`fixed` 固定个数 / `percent` 按比例，默认 fixed）、`reward_value`（默认 1 个灵石，后台随时可改）、
  `min_paid_fen`、`share_title`、`share_image_key`（后台上传）、`share_image_url`（外部 https 地址）。
  比例算法：`实付 ÷ 灵石单价 × value%`，**四舍五入，至少 1 个**。
* 触发订单后来被退款（后台退灵石、会员退款、微信商户平台外部退款）：奖励行标记 `order_refunded`，
  只记录不自动扣回，后台「邀请记录」可筛选。
* 转发封面：后台上传的图存私有桶，经公开接口 `GET /api/v3/invite/card` 输出（链接不会过期）；
  没上传就用外部地址；都没有小程序用内置 `assets/invite-card.jpg`。

## 协议管理

* 表 `v3_agreements`（slug：`service` / `privacy` / `gems_membership`），每次发布或回滚新增一行，版本号自增，
  同一 slug 只有一行 `is_active`。迁移写入三份定稿正文作为 v1（正文在 `src/nadou/v3/agreement_seed.py`）。
* 公开：`GET /api/v3/agreements`、`GET /api/v3/agreements/{slug}`（最新生效版，含切好的章节）。
* 后台「协议管理」：上传 `.docx` / `.txt` / `.md` → 预览 → 在线改 → 确认发布；历史列表一键回滚（回滚也是新增一版）。
  `.docx` 只用标准库解析（zipfile + xml.etree），拒绝带 DOCTYPE/ENTITY 的文件，上限 5MB。
  章节标题识别：「第 X 条 / 章 / 节」开头的短行、「附件 N：」、Word 标题样式、Markdown 的 `#`。
* 小程序协议页先显示内置定稿正文（`miniprogram/utils/docs-data.js`），再拉接口换成线上最新版；失败保持内置。
  改定稿正文：改 `agreement_seed.py`，运行 `python scripts/gen_agreement_docs.py`（pytest 会校验两边一致）。
