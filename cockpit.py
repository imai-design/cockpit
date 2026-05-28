#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
殿のお台帳 — Cockpit
====================
殿が今までご下命された全ての御用を、家来総出で対応するための司令塔。

データソース (Vault 3本柱 + 旧構造の両対応):
  - Vault/夢/                  進行中プロジェクト（新構造）
  - Vault/Projects/            移行未完の旧プロジェクト
  - Vault/夢/Cowork/           Vault内 Cowork
  - ~/Cowork/                  外部 Cowork (~)
  - Vault/アイデア日記/         アイデア md（新構造）
  - Vault/Ideas/               旧構造
  - Vault/アイデア日記/INBOX/   未整理メモ（新構造）
  - Vault/INBOX/                旧構造
  - Vault/アイデア日記/Tasks/   タスク
  - Vault/日記/                 Daily Note 過去14日（新構造）
  - Vault/Daily/                旧構造
  - Vault/日記/Personal/        個人系日記
  - ~/.claude/projects/<cwd-encoded>/*.jsonl (直近72h Claude Code セッション)

設定 (環境変数で上書き可能):
  COCKPIT_VAULT_ROOT       Obsidian Vault の絶対パス
                           (default: macOS の iCloud Obsidian 既定パス)
  COCKPIT_CLAUDE_PROJECTS  Claude Code projects ディレクトリの絶対パス
                           (default: ~/.claude/projects/<cwd-encoded>)
  COCKPIT_VAULT_NAME       Vault のフォルダ名 (COCKPIT_VAULT_ROOT 未指定時に使用)
                           (default: "NEW脳みそ")

実行:
  python3 cockpit.py            # ポート 5050 で起動、ブラウザ自動オープン
  python3 cockpit.py --port 7000
  python3 cockpit.py --no-open
  python3 cockpit.py --scan-once

依存: Python 3.10+ 標準ライブラリのみ（外部依存ゼロ）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import sys
import tempfile
import time
import threading
import subprocess
import urllib.parse
import socketserver
import http.server
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

# =============================================================================
# Configuration
# =============================================================================

HOME = Path.home()

# Vault root: 環境変数 COCKPIT_VAULT_ROOT で上書き可能
# 未指定時は macOS の iCloud Obsidian 既定パスを使用（VAULT_NAME も上書き可）
_DEFAULT_VAULT_NAME = os.environ.get("COCKPIT_VAULT_NAME", "NEW脳みそ")
_DEFAULT_VAULT_ROOT = HOME / "Library" / "Mobile Documents" / "iCloud~md~obsidian" / "Documents" / _DEFAULT_VAULT_NAME
VAULT_ROOT = Path(os.environ["COCKPIT_VAULT_ROOT"]).expanduser() if os.environ.get("COCKPIT_VAULT_ROOT") else _DEFAULT_VAULT_ROOT

# Vault 3本柱（2026-05-27 大改装）— 新旧両構造を読む
PROJECT_DIRS = [VAULT_ROOT / "夢", VAULT_ROOT / "Projects"]
PROJECT_EXCLUDE_SUBDIRS = {"Cowork"}  # 夢/Cowork は別カテゴリで処理
VAULT_COWORK_DIRS = [VAULT_ROOT / "夢" / "Cowork"]
COWORK_ROOT = HOME / "Cowork"   # 外部 Cowork

IDEAS_DIRS = [VAULT_ROOT / "アイデア日記", VAULT_ROOT / "Ideas"]
IDEAS_EXCLUDE_SUBDIRS = {"INBOX", "Tasks"}
INBOX_DIRS = [VAULT_ROOT / "アイデア日記" / "INBOX", VAULT_ROOT / "INBOX"]
TASKS_DIRS = [VAULT_ROOT / "アイデア日記" / "Tasks"]
DAILY_DIRS = [VAULT_ROOT / "日記", VAULT_ROOT / "Daily"]
PERSONAL_DAILY_DIRS = [VAULT_ROOT / "日記" / "Personal", VAULT_ROOT / "Personal"]

# Claude Code projects dir: 環境変数 COCKPIT_CLAUDE_PROJECTS で上書き可能
# 未指定時は現在の cwd から Claude Code 標準の命名規則で自動検出
# (Claude Code は cwd の "/" を "-" に置換してディレクトリ名にする)
def _detect_claude_projects_dir() -> Path:
    cwd_encoded = str(Path.cwd()).replace("/", "-")
    return HOME / ".claude" / "projects" / cwd_encoded

CLAUDE_PROJECTS = Path(os.environ["COCKPIT_CLAUDE_PROJECTS"]).expanduser() if os.environ.get("COCKPIT_CLAUDE_PROJECTS") else _detect_claude_projects_dir()

SELF_DIR = Path(__file__).parent.resolve()
STATIC_DIR = SELF_DIR / "static"
DATA_DIR = SELF_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

JST = timezone(timedelta(hours=9))
NOW = lambda: datetime.now(JST)

DAILY_LOOKBACK_DAYS = 14
RECENT_SESSION_COUNT = 30
SCAN_CACHE_FILE = DATA_DIR / "scan.json"

ARTIFACT_EXTENSIONS = {
    ".html", ".md", ".py", ".js", ".ts", ".tsx", ".json", ".yaml", ".yml",
    ".sh", ".css", ".sql", ".txt", ".pdf", ".png", ".jpg", ".jpeg", ".svg",
    ".gif", ".webp", ".csv", ".mp3", ".mp4", ".srt", ".vtt", ".m4a",
}
SKIP_FILES = {".DS_Store", "Thumbs.db"}

# =============================================================================
# Utilities
# =============================================================================

def safe_read_text(p: Path, max_bytes: int = 65536) -> str:
    try:
        if not p.exists() or not p.is_file():
            return ""
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            return f.read(max_bytes)
    except Exception:
        return ""

def file_mtime(p: Path) -> datetime:
    try:
        return datetime.fromtimestamp(p.stat().st_mtime, tz=JST)
    except Exception:
        return datetime(2000, 1, 1, tzinfo=JST)

def relative_time(dt: datetime) -> str:
    now = NOW()
    delta = now - dt
    secs = int(delta.total_seconds())
    if secs < 60: return "たった今"
    if secs < 3600: return f"{secs // 60}分前"
    if secs < 86400: return f"{secs // 3600}時間前"
    if secs < 86400 * 2: return "昨日"
    if secs < 86400 * 30: return f"{secs // 86400}日前"
    if secs < 86400 * 365: return f"{secs // (86400 * 30)}ヶ月前"
    return f"{secs // (86400 * 365)}年前"

def make_id(prefix: str, key: str) -> str:
    h = hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]
    return f"{prefix}-{h}"

def truncate(s: str, limit: int = 280) -> str:
    s = s.strip()
    if len(s) <= limit: return s
    return s[: limit - 1] + "…"

def parse_frontmatter(text: str) -> dict[str, Any]:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 4)
    if end < 0: return {}
    block = text[4:end].strip()
    out: dict[str, Any] = {}
    for line in block.splitlines():
        if not line.strip(): continue
        m = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        if m:
            k, v = m.group(1), m.group(2).strip()
            if v == "":
                out[k] = {}
            else:
                if v.startswith("[") and v.endswith("]"):
                    out[k] = [t.strip().strip("\"'") for t in v[1:-1].split(",") if t.strip()]
                else:
                    out[k] = v.strip("\"'")
    return out

def strip_frontmatter(text: str) -> str:
    if text.startswith("---"):
        end = text.find("\n---", 4)
        if end >= 0:
            return text[end + 4:].lstrip("\n")
    return text

# =============================================================================
# Status inference
# =============================================================================

COMPLETED_KEYWORDS = ["完遂", "完了", "ローンチ済", "公開済", "本番反映", "出荷", "リリース完了", "✅", "✓ 完了", "DONE", "shipped", "merged"]
STALE_THRESHOLD_DAYS = 14

def infer_status(*, frontmatter_status: str | None, last_mod: datetime, text_sample: str) -> str:
    if frontmatter_status:
        s = frontmatter_status.lower()
        if s in ("done", "completed", "shipped", "complete"): return "completed"
        if s in ("in_progress", "wip", "active", "ongoing"): return "in_progress"
        if s in ("pending", "todo", "kickoff", "planning"): return "pending"
    age_days = (NOW() - last_mod).total_seconds() / 86400
    sample = text_sample[:2000]
    for kw in COMPLETED_KEYWORDS:
        if kw in sample: return "completed"
    if age_days < 1: return "in_progress"
    if age_days < STALE_THRESHOLD_DAYS: return "in_progress"
    return "stale"

# =============================================================================
# Artifact extraction
# =============================================================================

def collect_artifacts(folder: Path, max_files: int = 50) -> list[dict[str, Any]]:
    if not folder.exists() or not folder.is_dir():
        return []
    out: list[dict[str, Any]] = []
    candidates: list[Path] = []
    try:
        for p in folder.rglob("*"):
            if p.name in SKIP_FILES: continue
            if not p.is_file(): continue
            if any(part.startswith(".") for part in p.parts): continue
            if p.suffix.lower() not in ARTIFACT_EXTENSIONS: continue
            candidates.append(p)
    except Exception:
        return out
    candidates.sort(key=lambda x: x.stat().st_mtime if x.exists() else 0, reverse=True)
    for p in candidates[:max_files]:
        try:
            size = p.stat().st_size
        except Exception:
            size = 0
        out.append({
            "name": p.name,
            "rel_path": str(p.relative_to(folder)),
            "abs_path": str(p),
            "size": size,
            "mtime": file_mtime(p).isoformat(),
            "kind": p.suffix.lower().lstrip("."),
        })
    return out

# =============================================================================
# Scanners
# =============================================================================

def _build_project_item(entry: Path, kind_label: str = "🏯 Project", kind: str = "project") -> dict[str, Any]:
    readme = None
    for cand in ["00_README.md", "README.md", "01_README.md"]:
        if (entry / cand).exists():
            readme = entry / cand; break
    text = safe_read_text(readme) if readme else ""
    fm = parse_frontmatter(text)
    body = strip_frontmatter(text)
    title = fm.get("title") or entry.name
    m = re.search(r"^#\s+(.+)$", body, re.M)
    if m: title = m.group(1).strip()
    tags = fm.get("tags") or []
    if isinstance(tags, str): tags = [tags]
    summary_lines: list[str] = []
    for line in body.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("|") or line.startswith("-"): continue
        summary_lines.append(line)
        if len(" ".join(summary_lines)) > 250: break
    summary = truncate(" ".join(summary_lines), 280) if summary_lines else "（READMEの説明なし）"
    try:
        last_mod = max((file_mtime(p) for p in entry.rglob("*") if p.is_file()), default=file_mtime(entry))
    except Exception:
        last_mod = file_mtime(entry)
    status = infer_status(frontmatter_status=fm.get("status"), last_mod=last_mod, text_sample=body)
    artifacts = collect_artifacts(entry)
    try:
        relative_to_vault = str(entry.relative_to(VAULT_ROOT))
    except ValueError:
        relative_to_vault = str(entry)
    return {
        "id": make_id(kind[:4], str(entry)),
        "title": title,
        "kind": kind,
        "kind_label": kind_label,
        "source_path": str(entry),
        "source_relative": relative_to_vault,
        "primary_file": str(readme) if readme else "",
        "status": status,
        "last_modified": last_mod.isoformat(),
        "last_modified_relative": relative_time(last_mod),
        "tags": tags,
        "summary": summary,
        "artifacts": artifacts,
        "artifact_count": len(artifacts),
        "launch_cwd": str(entry),
        "launch_label": "▶ Claude Code で続きを実行",
    }

def scan_projects() -> list[dict[str, Any]]:
    """夢/ と Projects/ を併読、フォルダ名で重複排除（新パス優先）"""
    items: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for base in PROJECT_DIRS:
        if not base.exists(): continue
        for entry in sorted(base.iterdir()):
            if not entry.is_dir(): continue
            if entry.name in PROJECT_EXCLUDE_SUBDIRS: continue
            if entry.name.startswith("."): continue
            if entry.name in seen_names: continue
            seen_names.add(entry.name)
            items.append(_build_project_item(entry))
    return items

def _build_md_item(entry: Path, *, kind: str, kind_label: str,
                   default_status: str, launch_label: str) -> dict[str, Any]:
    text = safe_read_text(entry)
    fm = parse_frontmatter(text)
    body = strip_frontmatter(text)
    title = entry.stem
    m = re.search(r"^#\s+(.+)$", body, re.M)
    if m: title = m.group(1).strip()
    summary = ""
    for line in body.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            summary = truncate(line, 240); break
    if not summary: summary = "（記述なし）"
    last_mod = file_mtime(entry)
    status = infer_status(frontmatter_status=fm.get("status"), last_mod=last_mod, text_sample=body) if fm.get("status") else default_status
    # idea-specific: 1 day stale → pending
    if kind == "idea" and status == "in_progress" and (NOW() - last_mod).total_seconds() > 86400:
        status = "pending"
    try:
        rel = str(entry.relative_to(VAULT_ROOT))
    except ValueError:
        rel = str(entry)
    return {
        "id": make_id(kind[:4], str(entry)),
        "title": title,
        "kind": kind,
        "kind_label": kind_label,
        "source_path": str(entry),
        "source_relative": rel,
        "primary_file": str(entry),
        "status": status,
        "last_modified": last_mod.isoformat(),
        "last_modified_relative": relative_time(last_mod),
        "tags": fm.get("tags") or [],
        "summary": summary,
        "artifacts": [{
            "name": entry.name, "rel_path": entry.name, "abs_path": str(entry),
            "size": entry.stat().st_size, "mtime": last_mod.isoformat(), "kind": "md",
        }],
        "artifact_count": 1,
        "launch_cwd": str(entry.parent),
        "launch_label": launch_label,
    }

def scan_ideas() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for base in IDEAS_DIRS:
        if not base.exists(): continue
        for entry in sorted(base.iterdir()):
            if entry.is_dir(): continue
            if entry.suffix != ".md" or entry.name.startswith("."): continue
            if entry.name in seen: continue
            seen.add(entry.name)
            items.append(_build_md_item(entry, kind="idea", kind_label="💡 Idea",
                                        default_status="pending",
                                        launch_label="▶ アイデアを具体化"))
    return items

def scan_daily_todos() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    today = NOW().date()
    cutoff = today - timedelta(days=DAILY_LOOKBACK_DAYS)
    md_files: list[tuple[datetime, Path]] = []
    seen_names: set[str] = set()
    for base in DAILY_DIRS:
        if not base.exists(): continue
        for p in base.glob("*.md"):
            if p.name in seen_names: continue
            m = re.match(r"^(\d{4}-\d{2}-\d{2})\.md$", p.name)
            if not m: continue
            try:
                d = datetime.strptime(m.group(1), "%Y-%m-%d").date()
            except Exception:
                continue
            if d < cutoff: continue
            seen_names.add(p.name)
            md_files.append((datetime.combine(d, datetime.min.time(), tzinfo=JST), p))
    md_files.sort(reverse=True)
    for dt, p in md_files:
        text = safe_read_text(p)
        m = re.search(r"##\s*今日やったこと\s*\n(.+?)(?:\n##|\Z)", text, re.S)
        if not m: continue
        section = m.group(1)
        for line in section.splitlines():
            if not re.match(r"^- ", line): continue
            t = line[2:].strip()
            t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
            if len(t) < 8: continue
            title = truncate(t, 110)
            try:
                rel = str(p.relative_to(VAULT_ROOT))
            except ValueError:
                rel = str(p)
            items.append({
                "id": make_id("daily", f"{p.name}:{line[:80]}"),
                "title": title,
                "kind": "daily",
                "kind_label": f"📅 Daily {p.stem}",
                "source_path": str(p),
                "source_relative": rel,
                "primary_file": str(p),
                "status": "completed",
                "last_modified": dt.isoformat(),
                "last_modified_relative": relative_time(dt),
                "tags": [],
                "summary": truncate(t, 280),
                "artifacts": [],
                "artifact_count": 0,
                "launch_cwd": str(p.parent),
                "launch_label": "📝 Daily を開く",
            })
    return items

def scan_inbox() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for base in INBOX_DIRS:
        if not base.exists(): continue
        for entry in sorted(base.iterdir()):
            if entry.is_dir(): continue
            if entry.suffix != ".md" or entry.name.startswith("."): continue
            if entry.name in seen: continue
            seen.add(entry.name)
            items.append(_build_md_item(entry, kind="inbox", kind_label="📥 INBOX",
                                        default_status="pending",
                                        launch_label="▶ INBOX を裁く"))
    return items

def scan_tasks() -> list[dict[str, Any]]:
    """アイデア日記/Tasks/ の tasks.md などからタスク行を抽出"""
    items: list[dict[str, Any]] = []
    for base in TASKS_DIRS:
        if not base.exists(): continue
        for entry in sorted(base.iterdir()):
            if entry.is_dir(): continue
            if entry.suffix != ".md" or entry.name.startswith("."): continue
            text = safe_read_text(entry)
            last_mod = file_mtime(entry)
            try:
                rel = str(entry.relative_to(VAULT_ROOT))
            except ValueError:
                rel = str(entry)
            # parse "- [ ]" / "- [x]" check items
            for idx, line in enumerate(text.splitlines()):
                m = re.match(r"^\s*-\s*\[( |x|X)\]\s+(.+)$", line)
                if not m: continue
                done = m.group(1).lower() == "x"
                title_text = m.group(2).strip()
                if len(title_text) < 3: continue
                items.append({
                    "id": make_id("task", f"{entry.name}:{idx}:{title_text[:60]}"),
                    "title": truncate(title_text, 110),
                    "kind": "task",
                    "kind_label": "📋 Task",
                    "source_path": str(entry),
                    "source_relative": rel,
                    "primary_file": str(entry),
                    "status": "completed" if done else "pending",
                    "last_modified": last_mod.isoformat(),
                    "last_modified_relative": relative_time(last_mod),
                    "tags": [],
                    "summary": truncate(title_text, 280),
                    "artifacts": [],
                    "artifact_count": 0,
                    "launch_cwd": str(entry.parent),
                    "launch_label": "▶ タスクを進める",
                })
    return items

def scan_cowork() -> list[dict[str, Any]]:
    """Vault配下 夢/Cowork/ と 外部 ~/Cowork/ を併読、フォルダ名で重複排除（Vault側優先）"""
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    # 1) Vault 内 Cowork（新構造）
    for base in VAULT_COWORK_DIRS:
        if not base.exists(): continue
        for entry in sorted(base.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."): continue
            if entry.name in seen: continue
            seen.add(entry.name)
            item = _build_project_item(entry, kind_label="🏢 Cowork (Vault)", kind="cowork")
            items.append(item)
    # 2) 外部 ~/Cowork/
    if COWORK_ROOT.exists():
        for entry in sorted(COWORK_ROOT.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."): continue
            if entry.name in seen: continue
            seen.add(entry.name)
            item = _build_project_item(entry, kind_label="🏢 Cowork", kind="cowork")
            try:
                item["source_relative"] = str(entry.relative_to(HOME))
            except ValueError:
                pass
            items.append(item)
    return items

def scan_recent_sessions() -> list[dict[str, Any]]:
    if not CLAUDE_PROJECTS.exists(): return []
    items: list[dict[str, Any]] = []
    files = sorted(CLAUDE_PROJECTS.glob("*.jsonl"), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
    cutoff = NOW() - timedelta(hours=72)
    for jp in files[: RECENT_SESSION_COUNT * 2]:
        try:
            if file_mtime(jp) < cutoff: continue
            with open(jp, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()[-200:]
        except Exception:
            continue
        ai_title = None; cwd = None; last_user_text = None
        for line in lines:
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if not isinstance(obj, dict): continue
            if obj.get("aiTitle"): ai_title = obj["aiTitle"]
            if obj.get("cwd"): cwd = obj["cwd"]
            if obj.get("type") == "user":
                msg = obj.get("message") or {}
                content = msg.get("content")
                if isinstance(content, list):
                    chunks = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
                    txt = "\n".join(chunks).strip()
                elif isinstance(content, str):
                    txt = content.strip()
                else:
                    txt = ""
                if txt and not txt.startswith("Tool ") and not txt.startswith("<command-") and len(txt) > 5:
                    last_user_text = txt
        if not last_user_text or not cwd: continue
        title = ai_title or truncate(last_user_text.splitlines()[0], 90)
        last_mod = file_mtime(jp)
        items.append({
            "id": make_id("sess", jp.stem),
            "title": title,
            "kind": "session",
            "kind_label": "💬 Claude Code Session",
            "source_path": str(jp),
            "source_relative": jp.name,
            "primary_file": str(jp),
            "status": "in_progress" if (NOW() - last_mod).total_seconds() < 3600 else "stale",
            "last_modified": last_mod.isoformat(),
            "last_modified_relative": relative_time(last_mod),
            "tags": [],
            "summary": truncate(last_user_text, 320),
            "artifacts": [],
            "artifact_count": 0,
            "launch_cwd": cwd,
            "launch_label": "▶ このCWDで新規セッション",
        })
        if len(items) >= RECENT_SESSION_COUNT: break
    return items

# =============================================================================
# Aggregator
# =============================================================================

def scan_all() -> dict[str, Any]:
    started = time.time()
    projects = scan_projects()
    ideas = scan_ideas()
    daily = scan_daily_todos()
    inbox = scan_inbox()
    tasks = scan_tasks()
    cowork = scan_cowork()
    sessions = scan_recent_sessions()
    items = projects + ideas + daily + inbox + tasks + cowork + sessions
    items.sort(key=lambda x: x.get("last_modified", ""), reverse=True)
    kpis = {
        "total": len(items),
        "pending": sum(1 for i in items if i["status"] == "pending"),
        "in_progress": sum(1 for i in items if i["status"] == "in_progress"),
        "completed": sum(1 for i in items if i["status"] == "completed"),
        "stale": sum(1 for i in items if i["status"] == "stale"),
        "artifact_count": sum(i.get("artifact_count", 0) for i in items),
        "projects": len(projects),
        "ideas": len(ideas),
        "daily": len(daily),
        "inbox": len(inbox),
        "tasks": len(tasks),
        "cowork": len(cowork),
        "sessions": len(sessions),
    }
    today_str = NOW().strftime("%Y-%m-%d")
    kpis["completed_today"] = sum(
        1 for i in items if i["status"] == "completed" and i["last_modified"].startswith(today_str)
    )
    return {
        "generated_at": NOW().isoformat(),
        "scan_duration_sec": round(time.time() - started, 2),
        "kpis": kpis,
        "items": items,
    }

def save_scan(payload: dict[str, Any]) -> None:
    try:
        with open(SCAN_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[warn] failed to save scan cache: {e}", file=sys.stderr)

# =============================================================================
# Terminal launcher (AppleScript)
# =============================================================================

ODAICHO_PROMPT_DIR = Path(tempfile.gettempdir()) / "odaicho-prompts"

def _ensure_prompt_dir() -> None:
    try:
        ODAICHO_PROMPT_DIR.mkdir(parents=True, exist_ok=True)
        cutoff = time.time() - 3600
        for p in ODAICHO_PROMPT_DIR.glob("prompt-*.txt"):
            try:
                if p.stat().st_mtime < cutoff:
                    p.unlink()
            except Exception:
                pass
    except Exception as e:
        print(f"[warn] prompt dir prep failed: {e}", file=sys.stderr)

def build_auto_prompt(item: dict[str, Any]) -> str:
    """Generate the initial prompt for `claude` based on the item type."""
    title = item.get("title", "") or "(無題)"
    kind = item.get("kind", "") or "unknown"
    cwd = item.get("launch_cwd", "")
    rel_path = item.get("rel_path", "") or item.get("path", "")

    header = f"🐙 殿のお台帳より御用「{title}」を承った。"
    closing = (
        "進行中の判断は家来の責で進め、取り返しがつかぬ操作（公開・送信・大金支出・削除）の前のみ殿にご確認を仰げ。"
        "完了後は本ディレクトリに成果物を残し、簡潔に殿へ報告せよ。"
    )

    if kind in ("project", "cowork"):
        return (
            f"{header}\n\n"
            f"このディレクトリ ({cwd}) 直下の `README.md` / `00_README.md` / `index.md` 等を順に読み、"
            f"プロジェクトの目的・現状・未完了項目を把握せよ。\n"
            f"そのうえで『次にやるべき一歩』を即座に着手し、必要なら関連サブフォルダ（管理/、scripts/、docs/、output/等）も探索せよ。\n\n"
            f"{closing}"
        )
    if kind == "idea":
        return (
            f"{header}\n\n"
            f"このアイデアメモ ({rel_path or cwd}) を読み込み、構想を具体化せよ。"
            f"実装に値する御用なら、新たに `夢/タイトル (YYYY-MM-DD)/` プロジェクト箱を作って着手せよ。\n\n"
            f"{closing}"
        )
    if kind == "inbox":
        return (
            f"{header}\n\n"
            f"このINBOXメモを読み、必要なアクション（整理／格上げ／実行）を判断・実行せよ。"
            f"処理後は整理結果を報告せよ。\n\n"
            f"{closing}"
        )
    if kind == "task":
        return (
            f"{header}\n\n"
            f"このタスクを完遂まで進めよ。完了したら結果を簡潔に報告し、タスクファイルにチェックを入れよ。\n\n"
            f"{closing}"
        )
    if kind == "daily":
        return (
            f"{header}\n\n"
            f"該当日の日記を再確認し、『今日やったこと』内の未完了・継続案件を抽出して進めよ。\n\n"
            f"{closing}"
        )
    if kind == "session":
        return (
            f"{header}\n\n"
            f"このjsonlセッションの直近の文脈を踏まえ、中断された作業を再開せよ。"
            f"必要なら関連プロジェクト箱・READMEも参照せよ。\n\n"
            f"{closing}"
        )
    return f"{header}\n\n状況を把握し、次の一歩を実行せよ。\n\n{closing}"

def launch_claude_in_terminal(cwd: str, title: str = "", prompt: str = "") -> dict[str, Any]:
    if not os.path.isdir(cwd):
        return {"ok": False, "error": f"cwd not found: {cwd}"}

    cwd_q = shlex.quote(cwd)
    banner = shlex.quote(f"🐙 殿のお台帳 — {title}")
    prompt_used = False
    if prompt:
        _ensure_prompt_dir()
        try:
            stamp = f"{int(time.time()*1000)}-{os.getpid()}-{abs(hash(title)) % 100000}"
            prompt_path = ODAICHO_PROMPT_DIR / f"prompt-{stamp}.txt"
            prompt_path.write_text(prompt, encoding="utf-8")
            ppath_q = shlex.quote(str(prompt_path))
            claude_cmd = (
                f"__PROMPT__=\"$(cat {ppath_q})\" && rm -f {ppath_q} && "
                f"claude \"$__PROMPT__\""
            )
            prompt_used = True
        except Exception as e:
            print(f"[warn] prompt file write failed: {e}", file=sys.stderr)
            claude_cmd = "claude"
    else:
        claude_cmd = "claude"

    shell_cmd = (
        f"cd {cwd_q} && clear && echo {banner} && {claude_cmd}"
    )

    apple_safe = shell_cmd.replace("\\", "\\\\").replace('"', '\\"')
    apple_script = (
        'tell application "Terminal"\n'
        '    activate\n'
        f'    do script "{apple_safe}"\n'
        'end tell\n'
    )
    try:
        result = subprocess.run(
            ["osascript", "-e", apple_script],
            capture_output=True, text=True, timeout=15,
        )
        if result.returncode != 0:
            return {"ok": False, "error": result.stderr.strip()}
        return {"ok": True, "cwd": cwd, "title": title, "prompt_used": prompt_used}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def open_path(path: str) -> dict[str, Any]:
    try:
        subprocess.run(["open", path], check=True)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}

# =============================================================================
# Claude Agents (live sessions)
# =============================================================================

def fetch_claude_agents_live() -> dict[str, Any]:
    """`claude agents --json` を呼び出し、現在の背景セッション一覧を取得。

    失敗時（タイムアウト・コマンド非存在・JSONパース不可）でも 200 で返せる形に整える。
    """
    try:
        result = subprocess.run(
            ["claude", "agents", "--json"],
            capture_output=True, text=True, timeout=4, shell=False,
        )
    except FileNotFoundError:
        return {"sessions": [], "error": "claude command not found"}
    except subprocess.TimeoutExpired:
        return {"sessions": [], "error": "claude agents timed out (>4s)"}
    except Exception as e:
        return {"sessions": [], "error": f"subprocess error: {e}"}

    if result.returncode != 0:
        return {"sessions": [], "error": f"exit {result.returncode}: {result.stderr.strip()[:200]}"}

    try:
        parsed = json.loads(result.stdout or "[]")
    except json.JSONDecodeError as e:
        return {"sessions": [], "error": f"json parse error: {e}"}

    if isinstance(parsed, list):
        return {"sessions": parsed}
    if isinstance(parsed, dict) and "sessions" in parsed:
        return {"sessions": parsed.get("sessions") or []}
    return {"sessions": [], "error": "unexpected json shape"}

# =============================================================================
# HTTP Server
# =============================================================================

class CockpitHandler(http.server.SimpleHTTPRequestHandler):
    server_version = "Tonono-Odaicho/1.0"
    last_scan_lock = threading.Lock()
    last_scan_payload: dict[str, Any] | None = None
    last_scan_time = 0.0
    SCAN_TTL = 8.0

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _serve_file(self, path: Path, content_type: str | None = None) -> None:
        if not path.exists() or not path.is_file():
            self.send_response(404); self.end_headers(); return
        if content_type is None:
            ct_map = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                      ".js": "application/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
                      ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".svg": "image/svg+xml",
                      ".md": "text/markdown; charset=utf-8", ".txt": "text/plain; charset=utf-8",
                      ".pdf": "application/pdf"}
            content_type = ct_map.get(path.suffix.lower(), "application/octet-stream")
        try:
            data = path.read_bytes()
        except Exception:
            self.send_response(500); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _do_scan(self, force: bool = False) -> dict[str, Any]:
        with self.__class__.last_scan_lock:
            now = time.time()
            if not force and self.__class__.last_scan_payload and (now - self.__class__.last_scan_time) < self.__class__.SCAN_TTL:
                return self.__class__.last_scan_payload
            payload = scan_all()
            save_scan(payload)
            self.__class__.last_scan_payload = payload
            self.__class__.last_scan_time = now
            return payload

    def log_message(self, format, *args):
        sys.stderr.write(f"[{self.log_date_time_string()}] {format % args}\n")

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        if path == "/api/scan":
            force = qs.get("force", ["0"])[0] == "1"
            payload = self._do_scan(force=force)
            self._send_json(payload); return
        if path == "/api/artifact":
            abs_path = (qs.get("path") or [""])[0]
            if not abs_path:
                self._send_json({"ok": False, "error": "missing path"}, status=400); return
            p = Path(abs_path)
            allowed_roots = [VAULT_ROOT, COWORK_ROOT, CLAUDE_PROJECTS]
            try:
                pr = p.resolve()
            except Exception:
                self._send_json({"ok": False, "error": "bad path"}, status=400); return
            if not any(str(pr).startswith(str(r.resolve())) for r in allowed_roots):
                self._send_json({"ok": False, "error": "outside allowed roots"}, status=403); return
            self._serve_file(p); return
        if path == "/api/health":
            self._send_json({"ok": True, "now": NOW().isoformat()}); return
        if path == "/api/agents-live":
            payload = fetch_claude_agents_live()
            self._send_json(payload); return
        if path == "/" or path == "/index.html":
            self._serve_file(STATIC_DIR / "index.html"); return
        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            self._serve_file(STATIC_DIR / rel); return
        bare = STATIC_DIR / path.lstrip("/")
        if bare.exists() and bare.is_file():
            self._serve_file(bare); return
        self.send_response(404); self.end_headers()
        self.wfile.write(b"not found")

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            body = {}
        if path == "/api/launch":
            iid = body.get("id")
            override_prompt = body.get("prompt")
            if iid:
                payload = self._do_scan()
                item = next((i for i in payload["items"] if i["id"] == iid), None)
                if not item:
                    self._send_json({"ok": False, "error": f"item not found: {iid}"}, status=404); return
                prompt = override_prompt if isinstance(override_prompt, str) and override_prompt.strip() else build_auto_prompt(item)
                res = launch_claude_in_terminal(cwd=item["launch_cwd"], title=item["title"], prompt=prompt)
            else:
                # Legacy fallback: caller passes cwd/title directly, no auto-prompt
                res = launch_claude_in_terminal(
                    cwd=body.get("cwd") or "",
                    title=body.get("title") or "",
                    prompt=override_prompt if isinstance(override_prompt, str) else "",
                )
            self._send_json(res); return
        if path == "/api/launch_many":
            ids = body.get("ids") or []
            results: list[dict[str, Any]] = []
            payload = self._do_scan()
            item_map = {i["id"]: i for i in payload["items"]}
            for iid in ids:
                it = item_map.get(iid)
                if not it:
                    results.append({"id": iid, "ok": False, "error": "not found"}); continue
                prompt = build_auto_prompt(it)
                res = launch_claude_in_terminal(cwd=it["launch_cwd"], title=it["title"], prompt=prompt)
                res["id"] = iid
                results.append(res)
                time.sleep(0.4)
            self._send_json({"results": results}); return
        if path == "/api/open":
            res = open_path(body.get("path") or "")
            self._send_json(res); return
        self._send_json({"ok": False, "error": "unknown endpoint"}, status=404)


class ThreadingTCPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

# =============================================================================
# Entry
# =============================================================================

def open_browser(url: str):
    time.sleep(0.4)
    try:
        subprocess.Popen(["open", "-a", "Google Chrome", url])
    except Exception:
        subprocess.Popen(["open", url])

def main():
    parser = argparse.ArgumentParser(description="殿のお台帳 (TAKO Personal Cockpit)")
    parser.add_argument("--port", type=int, default=5050)
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--scan-once", action="store_true")
    args = parser.parse_args()

    if args.scan_once:
        payload = scan_all()
        save_scan(payload)
        print(SCAN_CACHE_FILE)
        return

    print("🐙 殿のお台帳 — 初回スキャン中…", file=sys.stderr)
    payload = scan_all()
    save_scan(payload)
    CockpitHandler.last_scan_payload = payload
    CockpitHandler.last_scan_time = time.time()
    k = payload["kpis"]
    print(f"  → 御用 {k['total']} 件 (着手中 {k['in_progress']} / 未着手 {k['pending']} / 完了 {k['completed']} / 古 {k['stale']})", file=sys.stderr)
    print(f"  → 内訳: 🏯Project {k['projects']} / 💡Idea {k['ideas']} / 📅Daily {k['daily']} / 🏢Cowork {k['cowork']} / 📥INBOX {k['inbox']} / 📋Task {k.get('tasks', 0)} / 💬Session {k['sessions']}", file=sys.stderr)
    print(f"  → 成果物 {k['artifact_count']} 件", file=sys.stderr)

    addr = ("127.0.0.1", args.port)
    httpd = ThreadingTCPServer(addr, CockpitHandler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"\n🐙 起動: {url}\n   停止: Ctrl+C\n", file=sys.stderr)
    if not args.no_open:
        threading.Thread(target=open_browser, args=(url,), daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n👋 停止しました", file=sys.stderr)
        httpd.server_close()

if __name__ == "__main__":
    main()
