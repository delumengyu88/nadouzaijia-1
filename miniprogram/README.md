# 小律飞刀小程序 4.0.10

原生微信小程序（小律飞刀 4.0.10），目录就是本文件夹。底部四个标签是检索、线索、跑腿、我的。检索免费；APP 平台结果直接看，其他平台用 1 灵石解锁；获取来源和委托取证在跑腿页，只用微信支付；灵石按颗或套餐购买，长期有效；灵石红包转发到微信先领先得；「我的」里可以邀请好友，好友首次购买灵石或灵石套餐后送灵石。

默认 `mode` 为 `live`。体验版和正式版的 API 根地址只写在 `config.js` 的 `PRODUCTION_API_BASE`。`inadol.com` 在备案下来之前不可用于小程序。

## 导入微信开发者工具

1. 安装微信开发者工具（稳定版）。
2. 选择「导入项目」。
3. 目录选中本仓库里的 `miniprogram` 文件夹，不要选仓库根目录。
4. AppID 保持 `touristappid`，使用测试号或游客模式。不要把正式 AppID 写回仓库。命令行打开需要自己的测试号时，用仓库根的 `scripts/acceptance-miniprogram.sh`，它只写不提交的 `project.private.config.json`。
5. 编译。未登录时先完成微信一键登录。底部四个标签是检索、线索、跑腿、我的。

会员已停售，不再从「我的」或跑腿页进入。没有灵石转让入口。

## 本地数据与后端

开关在 `config.js`。体验版和正式版固定 `mode: live`，忽略未提交的 `config.local.js`。开发版可以把 `config.local.example.js` 复制为 `config.local.js` 来改 API 根地址。

登录调用 `wx.login`，再请求 `POST /api/v1/auth/wechat/login`。之后的业务请求走 `/api/v3/`，并自动带 `Authorization: Bearer`。

`trialMode` 为 true 时不发起微信支付。`calibrating` 为 true 时暂停充值和取证支付。默认两者都是 false。

## 4.0.10：邀请好友与协议

* 「我的」→「邀请好友」（`pages/invite/index`）：规则、转发按钮（标题和封面取后台「邀请奖励设置」，没配置时用内置 `assets/invite-card.jpg`）、已邀请人数、累计灵石和邀请记录。
* 分享卡片的路径带 `inviter=SENH…`。`app.js` 在启动和回到前台时记下它（`utils/invite.js`），第一次登录时随 `POST /api/v1/auth/wechat/login` 的 `inviter_uid` 交给服务端；服务端只在这次登录新建账号时绑定，老用户不会被补绑。
* 协议页先显示内置定稿正文（`utils/docs-data.js`，由 `scripts/gen_agreement_docs.py` 从后端生成），再拉 `/api/v3/agreements/{slug}` 换成后台最新发布的版本；接口失败保持内置正文。三份协议标题：《飞刀帮用户服务协议》《隐私处理规则》《灵石说明》。生产上已经发布的协议正文不会被这次迁移改写。
