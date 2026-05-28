# 🐙 Cockpit ― Personal Task Cockpit for Obsidian × Claude Code

> **殿のお台帳** ・ Obsidian Vault と Claude Code セッションをスキャンして、すべての「御用（task / project / idea / inbox）」を Kanban / List / Grid の3ビューで一望し、1クリックで別ターミナルに Claude Code を起こせるローカル司令塔。

**作者:** [@imai-design](https://github.com/imai-design)
**ライセンス:** MIT
**依存:** Python 3.10+ 標準ライブラリのみ（外部依存ゼロ）

---

## なぜ作ったか

Claude Code を使い始めると：

- やりたいこと（御用）が増える ⇄ どれに着手するか分からなくなる
- Obsidian Vault にメモは溜まる ⇄ 横断で見渡せない
- 複数の Claude セッションを並走させたい ⇄ ターミナルの行き先がわからなくなる

**Cockpit はこの3つを 1 画面で解決する。**

ローカルで `python3 cockpit.py` を1コマンド実行すると、ブラウザに「殿のお台帳」が開く。

- Obsidian Vault の `夢/` `アイデア日記/` `INBOX/` `日記/` `Cowork/` を全スキャン
- 直近72時間の Claude Code セッション履歴（`~/.claude/projects/<cwd>/*.jsonl`）も統合
- カード化された御用ごとに **「▶起こす」ボタン** を配置 → 押すと AppleScript で **新しいTerminal に Claude Code が立ち上がる**（タスク文脈付きの起動メッセージ込み）
- 「家来総出仕」で 複数御用を一括並列起動
- 起動済みカードは🟢点滅で「起動中」表示（localStorage で 24h 保持）

---

## スクリーンショット

> （後日追加）

---

## クイックスタート

### 1. 取得

```bash
git clone https://github.com/imai-design/cockpit.git
cd cockpit
```

### 2. 設定（macOS の iCloud Obsidian なら不要）

デフォルトは macOS の iCloud Obsidian Vault（`~/Library/Mobile Documents/iCloud~md~obsidian/Documents/NEW脳みそ`）を読みに行きます。

他の Vault を読ませたい場合、環境変数で上書き：

```bash
cp .env.example .env
# .env を編集して COCKPIT_VAULT_ROOT などを設定
source .env
```

または直接：

```bash
export COCKPIT_VAULT_ROOT=/path/to/your/vault
export COCKPIT_VAULT_NAME=YourVaultFolderName  # デフォルトvaultフォルダ名のみ上書きしたい時
export COCKPIT_CLAUDE_PROJECTS=~/.claude/projects/your-encoded-cwd
```

### 3. 起動

```bash
python3 cockpit.py
```

ブラウザが自動で `http://127.0.0.1:5050/` を開きます。

```bash
python3 cockpit.py --port 7000     # ポート変更
python3 cockpit.py --no-open       # ブラウザ自動オープン無効
python3 cockpit.py --scan-once     # 1回スキャンして即終了（CI/cron向け）
```

---

## 構造

```
cockpit/
├── cockpit.py          # 単一ファイル Python サーバ (HTTPServer + スキャナ)
├── static/
│   ├── index.html      # ダッシュボードUI (Tailwind via CDN)
│   ├── cockpit.css     # スタイル
│   └── cockpit.js      # クライアントロジック (3-view切替・起動・状態管理)
├── data/
│   └── scan.json       # スキャンキャッシュ (gitignore)
├── README.md
├── LICENSE
├── .env.example
└── .gitignore
```

---

## 殿/家来 トーンについて

UI とコードのコメントは「殿（ユーザー）」「家来（Claude Code）」という主従関係の和風トーンで統一されています。これは作者 [@imai-design](https://github.com/imai-design) のスタイルです。**気に入らなければ自由に書き換えてご利用ください**。Fork 大歓迎。

---

## 寄与・ライセンス

- Issue / PR 歓迎します
- ライセンス: MIT（自由に商用・改変可）
- Claude / Claude Code は Anthropic, PBC の商標です

---

## 関連

- 同作者の解説資料: [Agent view 運用ガイド](https://imai-design.github.io/agent-view-guide/)
