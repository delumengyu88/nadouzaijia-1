# 那豆在架小程序

原生微信小程序，目录就是本文件夹。当前是豆经济版本：找线索、豆铺、我的。检索免费，解锁和来源使用豆，委托取证走微信支付。

默认 `mode` 为 `live`。体验版和正式版的 API 根地址只写在 `config.js` 的 `PRODUCTION_API_BASE`。`inadol.com` 在备案下来之前不可用于小程序。

## 导入微信开发者工具

1. 安装微信开发者工具（稳定版）。
2. 选择「导入项目」。
3. 目录选中本仓库里的 `miniprogram` 文件夹，不要选仓库根目录。
4. AppID 保持 `touristappid`，使用测试号或游客模式。不要把正式 AppID 写回仓库。
5. 编译。未登录时先完成微信一键登录。底部三个标签是找线索、豆铺、我的。

本阶段没有会员、邀请码和豆转让入口。

## 本地数据与后端

开关在 `config.js`。体验版和正式版固定 `mode: live`，忽略未提交的 `config.local.js`。开发版可以把 `config.local.example.js` 复制为 `config.local.js` 来改 API 根地址。

登录调用 `wx.login`，再请求 `POST /api/v1/auth/wechat/login`。之后的业务请求走 `/api/v3/`，并自动带 `Authorization: Bearer`。

`trialMode` 为 true 时不发起微信支付。`calibrating` 为 true 时暂停充值和取证支付。默认两者都是 false。
