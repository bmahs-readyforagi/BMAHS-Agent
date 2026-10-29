#!/usr/bin/env bash
# Build a distributable macOS .app and .dmg for the BMAHS desktop client.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PACK="$ROOT/packaging/macos"
DIST="$ROOT/dist/macos"
VENV="${VENV:-$ROOT/.venv}"
PYTHON="${PYTHON:-$VENV/bin/python}"
VERSION="$("$PYTHON" -c 'from bmahs import __version__; print(__version__)')"
APP_NAME="BMAHS-Agent"
DMG_NAME="BMAHS-Agent-${VERSION}-macos"

cd "$ROOT"

if [[ ! -x "$PYTHON" ]]; then
  echo "找不到 Python：$PYTHON" >&2
  echo "请先创建虚拟环境并安装依赖：uv venv --python 3.12 .venv && source .venv/bin/activate && pip install -e '.[packaging]'" >&2
  exit 1
fi

echo "==> 安装打包依赖"
UV="${UV_BIN:-}"
if [[ -z "$UV" ]]; then
  if [[ -x "$HOME/.local/bin/uv" ]]; then
    UV="$HOME/.local/bin/uv"
  elif command -v uv >/dev/null 2>&1; then
    UV="$(command -v uv)"
  elif [[ -x /opt/homebrew/bin/uv ]]; then
    UV=/opt/homebrew/bin/uv
  else
    echo "找不到 uv，请先安装：https://docs.astral.sh/uv/" >&2
    exit 1
  fi
fi
echo "使用 uv: $UV"
"$UV" pip install -e ".[packaging]" --python "$PYTHON"

echo "==> 生成应用图标"
"$PYTHON" "$PACK/make_icns.py"

echo "==> PyInstaller 打包 .app"
rm -rf "$ROOT/build/bmahs" "$ROOT/dist/bmahs" "$ROOT/dist/${APP_NAME}.app"
"$PYTHON" -m PyInstaller "$PACK/bmahs.spec" --noconfirm --clean --distpath "$ROOT/dist" --workpath "$ROOT/build"

APP_SRC="$ROOT/dist/${APP_NAME}.app"
if [[ ! -d "$APP_SRC" ]]; then
  echo "未生成 $APP_SRC" >&2
  exit 1
fi

mkdir -p "$DIST"
rm -rf "$DIST/${APP_NAME}.app" "$DIST/${DMG_NAME}.dmg"
cp -R "$APP_SRC" "$DIST/${APP_NAME}.app"

echo "==> 制作 DMG"
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/bmahs-dmg.XXXXXX")"
cleanup() { rm -rf "$STAGE"; }
trap cleanup EXIT

cp -R "$DIST/${APP_NAME}.app" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
# Optional drop hint
cat > "$STAGE/安装说明.txt" <<'EOF'
将「BMAHS-Agent.app」拖到 Applications 即可安装。

应用显示名：基于大模型的硬件控制智能体

说明：
- 首次打开若被 Gatekeeper 拦截，可在「系统设置 → 隐私与安全性」允许，或右键「打开」。
- 本安装包未签名 / 未公证（开发构建）。
- 打包版已包含本机 mlx-whisper 语音识别（Apple Silicon）；首次听写会按设置下载/加载模型。
- 大模型接口在应用「设置」中配置（如本机 Ollama）。
EOF

# stamp version into the note
printf '\n版本：%s\n' "$VERSION" >> "$STAGE/安装说明.txt"

hdiutil create \
  -volname "BMAHS智能体 ${VERSION}" \
  -srcfolder "$STAGE" \
  -ov \
  -format UDZO \
  "$DIST/${DMG_NAME}.dmg"

echo
echo "完成："
echo "  App: $DIST/${APP_NAME}.app"
echo "  DMG: $DIST/${DMG_NAME}.dmg"
du -sh "$DIST/${APP_NAME}.app" "$DIST/${DMG_NAME}.dmg"
