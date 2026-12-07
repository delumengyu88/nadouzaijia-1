# 那豆在架

Backend skeleton for the 那豆在架 copyright-monitoring lookup service, plus the phase-1 workbench and the mini program. See [docs/DESIGN.md](docs/DESIGN.md) for the data model and the search permission rules.

## 验收（MacBook Air）

这一节给一台装了 Docker、git 和 python3、没有 Node 的 arm64 MacBook Air。工作台不需要本机安装 Python 或 Node：镜像是官方多架构的 `python:3.12-slim` 和 `postgres:16`。请用下面的 Docker 命令启动。不要在本机用 SQLite 跑 `seed-demo`：迁移里的表结构变更依赖 Postgres，SQLite 会在改约束时失败。

```bash
git clone https://github.com/delumengyu88/nadouzaijia-1.git
cd nadouzaijia-1
git checkout acceptance/2026-11-22
docker compose up --build -d
```

打开 http://localhost:8000/admin/

| 账号 | 密码 | 角色 |
|---|---|---|
| 演示管理员 | demo-pass-2026 | 管理员，可看全部页面 |
| 演示客服 | demo-pass-2026 | 客服：取证申请，以及只读的用户页和订单页。发放异常订单上的补发是订单页唯一的写操作 |

第一次启动会建库、迁移并写入明显的假数据。`NADOU_DATA_SOURCE=demo` 是 Compose 里的默认值。改成 `export` 并设置 `NADOU_TASK_EXPORT_PATH` 后，不再写入假业务数据，只保证演示管理员，索引用那份任务导出表。

### 页面

| 页面 | 地址 |
|---|---|
| W01 登录 | http://localhost:8000/admin/#/login |
| W02 取证申请 | http://localhost:8000/admin/#/w02 |
| W03 邀请码 | http://localhost:8000/admin/#/w03 |
| W04 用户与会员 | http://localhost:8000/admin/#/w04 |
| W05 订单 | http://localhost:8000/admin/#/w05 |
| W06 内容配置 | http://localhost:8000/admin/#/w06 |
| W08 操作日志 | http://localhost:8000/admin/#/w08 |
| W09 数据与索引 | http://localhost:8000/admin/#/w09 |

侧栏「客服消息 ↗」打开微信官方客服工具。W10 客服回复是第二期，不在这个工作台里。

### 小程序

1. 安装微信开发者工具稳定版。
2. 选择「导入项目」，不要选「新建」。
3. 目录选本仓库里的 `miniprogram` 文件夹，不要选仓库根目录。
4. AppID 填 `touristappid`，用测试号或游客模式。不要把正式 AppID 写回仓库。命令行打开时用 `scripts/acceptance-miniprogram.sh`，把测试 AppID 放在环境变量 `NADOU_MINIPROGRAM_APPID`，脚本只写不提交的 `project.private.config.json`。
5. 点「导入」，然后编译。未登录时先微信一键登录。底部五项是线索、订单、检索、灵石、我的。

默认 `miniprogram/config.js` 的 `mode` 是 `live`。体验版和正式版请求 `https://nadou.youroem.cn`。这个生产根地址只写在该文件的 `PRODUCTION_API_BASE`。`inadol.com` 在备案下来之前不可用于小程序。

要改连本机后端：复制 `miniprogram/config.local.example.js` 为 `config.local.js`，把 `apiBase` 写成 `http://localhost:8000`。然后在开发者工具的「详情 → 本地设置」里勾选「不校验合法域名」。不勾的话，工具会拦截发到本机的请求。这个覆盖只对开发版生效，不要提交。

页面和接口说明见 [miniprogram/README.md](miniprogram/README.md)。

### 停止和重置

停止容器，数据还在：

```bash
docker compose down
```

清掉数据库并在下次启动时重新灌入假数据：

```bash
docker compose down -v
docker compose up --build -d
```

### 还缺的外部条件

这些没有接上，演示也不假装已经接上：

- 正式小程序 AppID
- `inadol.com` 的 ICP 备案。备案下来之前，该域名不可用于小程序；小程序生产根地址是 `https://nadou.youroem.cn`
- 微信支付正式商户联调（服务端 JSAPI 已接，见 [docs/PAYMENTS.md](docs/PAYMENTS.md)；0.01 元测试档默认关闭）
- 大刀的只读索引账号
- CDN 签名（现在是本地假签名，不返回小程序可访问的绝对地址）
- 一台服务器和已备案的 https 域名（小程序当前使用 `https://nadou.youroem.cn`）

## Local workbench

The same Compose command is the one-command start. Images are the official multi-arch `python` and `postgres` images. Nothing here needs Node.

```bash
docker compose up --build -d
```

Open http://localhost:8000/admin/ and sign in as `演示管理员` / `demo-pass-2026` or `演示客服` / `demo-pass-2026`.

Copy `.env.example` only when you run the API on the host instead of in Compose. `NADOU_ALLOW_DEV_SEED` defaults off; Compose turns it on for the local database. `X-User-Id` is ignored in every environment. User APIs require an expiring Bearer session from WeChat login; the development seed flag never bypasses authentication.

The workbench API is under `/api/v1/admin`. Staff sign in with a username and password; the session is an httpOnly cookie, and the same token is accepted as a bearer. See [docs/DESIGN.md](docs/DESIGN.md) for roles, lockout, audit, evidence, and orders.

Hourly index import, after the database has been migrated:

```bash
NADOU_TASK_EXPORT_PATH=./export.csv python -m nadou index-run
```

`NADOU_TASK_EXPORT_PATH` is a local CSV. DingTalk alerts use `NADOU_DINGTALK_WEBHOOK_URL` and `NADOU_DINGTALK_WEBHOOK_SECRET` when both are set. Leave them empty to disable alerts. Do not commit real values. `NADOU_TRUSTED_PROXIES` defaults to `127.0.0.1`. The recorded client address is the direct peer, unless that peer is allowed by this setting to supply `X-Forwarded-For`. When uvicorn is started with `--proxy-headers`, it trusts `127.0.0.1` by default and rewrites the peer address once, so do not also pass `--proxy-headers` when running the backend directly on the machine, or the address is handled twice.

## 创建第一个工作台管理员

生产库的 `staff_accounts` 一开始是空的。数据库迁移完成之后，在服务器上创建管理员。连接用已经配置好的 `DATABASE_URL`。这个命令不读取 `NADOU_ALLOW_DEV_SEED`，也不写入演示账号。

交互式输入密码两次，输入时不会回显：

```bash
python -m nadou create-admin <用户名>
```

脚本从标准输入读一行密码。不要把密码写在命令行参数里：

```bash
python -m nadou create-admin <用户名> < /path/to/password-file
```

生成随机密码，并且只在终端打印一次：

```bash
python -m nadou create-admin <用户名> --generate
```

密码至少 12 个字符，最长 128 个字符。用户名已存在时命令失败退出，不会改掉原来的密码。只有加上 `--reset-password` 才会重置这个管理员的密码。旧密码随即不能登录，这个账号尚未过期的会话一并作废，登录锁定也会清掉。账号还不存在时，`--reset-password` 同样失败，不会顺便新建。同名的客服账号不会被这个命令改掉。审计记录只写下账号名和角色。

不要把真实用户名、密码、地址或数据库连接写进仓库。

## Tests

```bash
pip install -e ".[dev]"
ruff check .
ruff format --check .
pytest
```

The mini program has no build step. CI runs `node scripts/check-miniprogram.js`. That script checks syntax, tags, `wx:for` keys, image paths, and WXSS. `miniprogram-ci` is not in CI: it needs a real AppID and upload key, and `touristappid` cannot stand in for them.


### 短片名待复核

运行 `alembic upgrade head` 将配置表 `review_program_titles` 初始化为家庭、远方、狗，并把这些规范化片名现有的 `consensus` 记录改为 `review`。旧迁移不变。配置表可通过运维数据库操作维护（无工作台入口），按与索引相同的节目名规范化后整词匹配。新的共识 xlsx 导入及通过 `IndexRecordStore` 的增量写入都会读取该表；更改配置后应重新导入受影响记录。任务 CSV 只更新任务元数据，不生成命中记录。

`hit_type=review`（待复核）不会进入用户命中、平台数、锁定统计、解锁价格或用户 xlsx；只有待复核记录的节目显示未命中。`consensus` 为已计入，原有 `dispute` 继续隐藏。本轮不新增审核页面、审核操作接口或 `excluded` 状态。重新导入名单中的共识记录会重新进入待复核。

只读导出待复核 CSV（连接地址来自现有 `DATABASE_URL` 配置）：

```bash
python -m nadou export-review > data/review.csv
```

列为 task_id、片名、平台、命中帧数、时间戳；时间戳列保存 JSON 数组，保留全部命中时间。该文件被 data/ 默认忽略规则覆盖，不提交。命令不改复核状态，不导出图片地址。回滚 0007 会将待复核记录转为原有隐藏的 `dispute`，避免自动变成可计费记录；不能恢复迁移前的可见状态。


## WeChat login

Set `NADOU_WX_APPID` and `NADOU_WX_APPSECRET` in the server environment; `.env.example` intentionally leaves both blank. Run `alembic upgrade head` before starting the API (0008 adds `user_sessions`). Production uses `APP_ENV=production` and `NADOU_ALLOW_DEV_SEED=0`, alongside the existing `DATABASE_URL` configuration.

The mini program sends `POST /api/v1/auth/wechat/login` with `{ "code": "<wx.login code>" }`. The server exchanges it with WeChat and creates or finds the user by openid. The response contains `token`, `token_type: "bearer"`, `expires_at`, and `user` (`id`, `tier`, membership expiry timestamps). `GET /api/v1/auth/me` returns the same user projection for an authenticated session. The server never returns or persists WeChat's session_key and never returns the AppSecret or openid to the client.

Send `Authorization: Bearer <token>` for search/report data, query exports, invite redemption and `/auth/me`. Sessions last seven days; only their SHA-256 digest is stored in the database. Missing, invalid or expired sessions return 401; banned accounts return 403. An invalid/used WeChat code returns 401, malformed input 422, and missing server configuration or upstream failure 503. Staff sessions remain separate and cannot be substituted with a user session.

Keep `touristappid` in source control. The mini program production API root is `https://nadou.youroem.cn`, written once as `PRODUCTION_API_BASE` in `miniprogram/config.js`. Experience and release builds ignore a local `apiBase`. `inadol.com` 在备案下来之前不可用于小程序。The server does not build absolute URLs for the mini program: report downloads return bytes on the request host, and derived image locators stay `signed://derived/` with no host. No new environment variable is required for that. Real WeChat login testing still needs the matching mini program identity in local developer settings. Python tests mock the WeChat network call, while `node scripts/check-miniprogram.js` includes login state checks for all three adapters. Test identities are minted only by `tests/user_helpers.py`, without a development authentication route.

## 体验版会员档位（正式版提交审核前必须拆除）

`NADOU_TRIAL_TOOLS` 默认 `0`，生产必须保持 `0`。只有它精确等于 `1`，并且 `user_may_use_test_tier` 放行当前用户，`POST /api/v1/dev/tier` 才可用。这个函数和微信支付 0.01 元测试档是同一道门：必须同时打开 `NADOU_WECHAT_PAY_TEST_TIER`，且用户 id 在 `NADOU_WECHAT_PAY_TEST_USERS`（默认空，只认用户 id，不要把真实账号写入仓库，也不要再设第二份名单）。白名单里的人因此也会看到 0.01 元档。服务端不看小程序的 `envVersion`、`Referer` 或任何版本请求头。

切换会立刻把该账号当前仍有效的普通会员和 VIP 改成到期，包括真实付过费的，而且不会按原来的到期时间恢复。白名单里只放测试账号。

正式版提交审核前，运维把 `NADOU_TRIAL_TOOLS` 改回 `0`，并删除该接口、`devtools` 包、相关测试和这段说明。`membership_dev` 留在 `TEST_PRODUCTS` 和 `ck_orders_product` 里，用来标记已经写下的订单，不要删。路径、请求、返回和 404 的含义见 [docs/DESIGN.md](docs/DESIGN.md) 的「体验版会员档位开关」。
