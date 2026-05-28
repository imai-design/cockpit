#!/usr/bin/env bash
# Cockpit セットアップスクリプト ― 依存ゼロ、これ叩くだけ
set -e

echo "🐙 Cockpit セットアップを開始します"
echo

# Python 3.10+ チェック
if ! command -v python3 &>/dev/null; then
  echo "❌ python3 が見つかりませぬ。Python 3.10+ をインストールしてくださいませ。"
  exit 1
fi

PY_VERSION=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
PY_MAJOR=$(python3 -c 'import sys; print(sys.version_info.major)')
PY_MINOR=$(python3 -c 'import sys; print(sys.version_info.minor)')

if [ "$PY_MAJOR" -lt 3 ] || { [ "$PY_MAJOR" -eq 3 ] && [ "$PY_MINOR" -lt 10 ]; }; then
  echo "❌ Python 3.10+ が必要にござります（現在: $PY_VERSION）。"
  exit 1
fi

echo "✅ Python $PY_VERSION 検出"

# .env テンプレートを案内
if [ ! -f .env ] && [ -f .env.example ]; then
  echo
  echo "ℹ️  .env が未作成です。デフォルト（macOS の iCloud Obsidian 既定パス）でよければそのまま起動できます。"
  echo "   他のVaultを使う場合は： cp .env.example .env && \$EDITOR .env"
fi

# data ディレクトリ
mkdir -p data

echo
echo "🎉 セットアップ完了。次は以下で起動してくださいませ："
echo
echo "    python3 cockpit.py"
echo
echo "ブラウザが自動で http://127.0.0.1:5050/ を開きます。"
