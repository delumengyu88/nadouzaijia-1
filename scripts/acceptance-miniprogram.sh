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
