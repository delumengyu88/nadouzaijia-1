#!/bin/sh
# 写一个不提交的本地配置，让开发版小程序访问本机验收后端。
set -eu
cd "$(dirname "$0")/.."
cat > miniprogram/config.local.js <<'EOF'
// 由 scripts/acceptance-miniprogram.sh 生成。已在 gitignore，不要提交。
module.exports = {
  mode: 'live',
  apiBase: 'http://127.0.0.1:8000'
}
EOF
echo "已写入 miniprogram/config.local.js。用微信开发者工具打开 miniprogram 目录，并选开发版。"

# 命令行打开 touristappid 会报「不存在此 AppID」。只把调用者自己的测试号写到不提交的私有配置。
APPID="${NADOU_MINIPROGRAM_APPID:-}"
if [ -z "$APPID" ]; then
  echo "未设置 NADOU_MINIPROGRAM_APPID。图形界面可用游客模式。命令行或截图需要你自己的测试 AppID，脚本会写到 miniprogram/project.private.config.json，不会改仓库里的 project.config.json。"
  exit 0
fi
printf '%s\n' "$APPID" | grep -Eq '^wx[0-9a-fA-F]{16}$' || {
  echo "NADOU_MINIPROGRAM_APPID 不是微信小程序 AppID 的样子（wx 加 16 位）。没有写入。" >&2
  exit 1
}
cat > miniprogram/project.private.config.json <<EOF
{
  "appid": "${APPID}",
  "projectname": "nadou-zaijia"
}
EOF
echo "已写入 miniprogram/project.private.config.json。这个文件不提交，里面是你本机的测试 AppID。"
