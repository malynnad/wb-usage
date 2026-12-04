#!/usr/bin/env bash
# 把 wb-usage 侧边栏扩展装进 WorkBuddy 的应用资源目录（bundled 来源）。
# 用法：bash extension/install.sh [WorkBuddy.app 路径] [内置会话数]
# 卸载：rm -rf "/Applications/WorkBuddy.app/Contents/Resources/app.asar.unpacked/resources/extensions/wb-usage"
set -euo pipefail

APP="${1:-/Applications/WorkBuddy.app}"
BUNDLE="${2:-8}"
ROOT="$(cd "$(dirname "$0")" && pwd)"
DST="$APP/Contents/Resources/app.asar.unpacked/resources/extensions/wb-usage"

[ -d "$APP" ] || { echo "找不到 $APP"; exit 1; }
[ -d "$(dirname "$DST")" ] || { echo "该 WorkBuddy 版本没有 extensions 目录"; exit 1; }

# 面板快照含个人会话数据，不进仓库（.gitignore 已排除），首次安装时就地生成
if [ ! -f "$ROOT/ui/index.html" ]; then
  echo "未找到面板快照，正在读取本机会话数据生成（首次约 1~2 秒）…"
  mkdir -p "$ROOT/ui"
  python3 "$ROOT/../scripts/usage.py" export -o "$ROOT/ui/index.html" \
    --days 30 --bundle "$BUNDLE" >/dev/null
  echo "已生成：$ROOT/ui/index.html"
fi

rm -rf "$DST"
mkdir -p "$DST"
cp -R "$ROOT/extension.json" "$ROOT/distribution.json" "$ROOT/assets" "$ROOT/ui" "$DST/"

echo "已安装到：$DST"
echo "重启 WorkBuddy 后，左侧栏会出现「用量」入口。"
