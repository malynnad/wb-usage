#!/usr/bin/env bash
# wb-usage v1.3.0 安装脚本（macOS / Linux）
# 作者：DannyLam · 与小窝（WorkBuddy AI 搭档）协作完成
# 用法：bash install.sh
set -euo pipefail

VERSION="1.3.0"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST="${HOME}/.workbuddy/skills/wb-usage"

echo "wb-usage ${VERSION}  by DannyLam"
echo

command -v python3 >/dev/null 2>&1 || { echo "需要 python3（macOS 自带即可）"; exit 1; }

if [ ! -d "${HOME}/.workbuddy" ]; then
  echo "没找到 ~/.workbuddy —— 先安装并登录 WorkBuddy 再回来装这个技能"
  exit 1
fi

# 直接在技能目录里跑（例如从 ~/.workbuddy/skills/wb-usage 执行）时不做拷贝
if [ "${SRC_DIR}" = "${DEST}" ]; then
  echo "当前就是技能目录，跳过拷贝：${DEST}"
  python3 "${DEST}/scripts/usage.py" --version
  exit 0
fi

if [ -d "${DEST}" ]; then
  echo "检测到已安装版本，将覆盖：${DEST}"
fi

mkdir -p "${DEST}"
for f in SKILL.md README.md README.en.md LICENSE; do
  if [ -f "${SRC_DIR}/${f}" ]; then
    cp "${SRC_DIR}/${f}" "${DEST}/${f}"
  fi
done
cp "${SRC_DIR}/install.sh" "${DEST}/install.sh"
chmod +x "${DEST}/install.sh"

# scripts / assets 整体替换，避免旧版残留文件
rm -rf "${DEST}/scripts" "${DEST}/assets"
cp -R "${SRC_DIR}/scripts" "${SRC_DIR}/assets" "${DEST}/"
rm -rf "${DEST}/scripts/__pycache__" "${DEST}/assets/.DS_Store" 2>/dev/null || true

echo "已安装到 ${DEST}"
echo
echo "自检："
python3 "${DEST}/scripts/usage.py" --version || true
echo
echo "试一下："
echo "  python3 ${DEST}/scripts/usage.py summary --days 7"
echo "  python3 ${DEST}/scripts/usage.py serve --port 8787 --open"
echo
echo "然后在 WorkBuddy 里直接说「看下用量统计」即可触发。"
echo "卸载：rm -rf ${DEST}"
