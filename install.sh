#!/usr/bin/env bash
# LLM Wiki + Lexi — macOS 安装脚本
# 用法：在终端中运行  bash install.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PAYLOAD_DIR="$SCRIPT_DIR/payload"
TARGET_DIR="${1:-$HOME/Documents/LLMWiki}"

echo "========================================"
echo " LLM Wiki + Lexi  macOS 安装"
echo "========================================"
echo ""
echo "安装到：$TARGET_DIR"
echo ""

# ---------- 检查 Python ----------
PYTHON=""
for candidate in python3 python3.14 python3.13 python3.12; do
    if command -v "$candidate" &>/dev/null; then
        ver=$("$candidate" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
        major=$("$candidate" -c "import sys; print(sys.version_info.major)")
        minor=$("$candidate" -c "import sys; print(sys.version_info.minor)")
        if [ "$major" -ge 3 ] && [ "$minor" -ge 12 ]; then
            PYTHON="$candidate"
            echo "✓ 找到 Python ${ver}：$(command -v "$candidate")"
            break
        fi
    fi
done

if [ -z "$PYTHON" ]; then
    echo "✗ 未找到 Python 3.12+。请安装 Python 后重试。"
    echo "  brew install python@3.14"
    exit 1
fi

# ---------- 复制 payload ----------
echo ""
echo "→ 复制知识库模板…"
mkdir -p "$TARGET_DIR"

# 使用 rsync 保留目录结构；排除已有的 sources/wiki 等用户数据
if command -v rsync &>/dev/null; then
    rsync -a --ignore-existing "$PAYLOAD_DIR/" "$TARGET_DIR/"
else
    cp -Rn "$PAYLOAD_DIR/"* "$TARGET_DIR/" 2>/dev/null || true
fi

echo "✓ 模板已复制到 $TARGET_DIR"

# ---------- 虚拟环境 ----------
echo ""
echo "→ 创建 Python 虚拟环境…"
VENV_DIR="$TARGET_DIR/.llmwiki/venv"
if [ ! -d "$VENV_DIR" ]; then
    "$PYTHON" -m venv "$VENV_DIR"
fi

VENV_PYTHON="$VENV_DIR/bin/python"
VENV_PIP="$VENV_DIR/bin/pip"

echo "→ 安装依赖…"
"$VENV_PIP" install --upgrade pip -q 2>/dev/null || true
"$VENV_PIP" install -r "$TARGET_DIR/requirements.txt"

echo "✓ 依赖已安装"

# ---------- 可选：抽取依赖 ----------
echo ""
echo "→ 安装 PDF / Office / OCR 抽取依赖（可选，用于自动解析文件内容）…"
"$VENV_PIP" install --quiet \
    pymupdf \
    python-docx \
    openpyxl \
    python-pptx \
    rapidocr-onnxruntime \
    numpy \
    2>/dev/null || echo "  部分抽取依赖安装失败（不影响核心功能）"

# ---------- 初始化 DSH 归档基线 ----------
echo ""
echo "→ 初始化 DSH 归档基线…"
cd "$TARGET_DIR"
"$VENV_PYTHON" tools/dsh_sync.py init 2>/dev/null || echo "  DSH 归档基线稍后可手动初始化"

# ---------- 快捷方式 ----------
echo ""
echo "→ 创建启动脚本…"
LAUNCHER="$TARGET_DIR/lexi.sh"
cat > "$LAUNCHER" << 'LAUNCHER_EOF'
#!/usr/bin/env bash
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
export DSH_CLI="${DSH_CLI:-}"
cd "$SCRIPT_DIR"
exec "$SCRIPT_DIR/.llmwiki/venv/bin/python" tools/dsh_wiki_button.py
LAUNCHER_EOF
chmod +x "$LAUNCHER"
echo "✓ 启动脚本：$LAUNCHER"

# ---------- 完成 ----------
echo ""
echo "========================================"
echo " 安装完成！"
echo "========================================"
echo ""
echo "启动 Lexi："
echo "  bash \"$LAUNCHER\""
echo ""
echo "或在 Finder 中双击 $LAUNCHER"
echo ""
echo "运行自检："
echo "  cd \"$TARGET_DIR\" && \"$VENV_PYTHON\" tools/doctor.py"
echo ""
echo "使用说明见：$TARGET_DIR/README.md"
echo ""
