#!/usr/bin/env python3
"""
Kanchan Nath — Project Showcase & Video Walkthrough Tracker Syncer.

Scans local project directories (~/Coding, ~/Desktop, ~/.gemini/antigravity/scratch,
~/Downloads, ~/.gemini/config/skills) and GitHub repositories (public + private),
merges with curated engineering/walkthrough metadata, preserves manual Sheet edits
(Video Status, Published Video Link, Notes), and updates all 4 Google Sheet tabs.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
ENRICH_PATH = BASE_DIR / "catalog_enrichment.json"
MANIFEST_PATH = BASE_DIR / "showcase_manifest.json"
IST = ZoneInfo("Asia/Kolkata")

TOP_PICKS_HEADERS = [
    "Rank",
    "Tier",
    "Showcase Score",
    "Project Name",
    "Category",
    "Source / Visibility",
    "Local Path",
    "GitHub / Live URL",
    "Core Tech Stack",
    "Engineering Proof & Skills Shown",
    "Walkthrough Video Hook & Angle",
    "Demo Walkthrough Flow",
    "Last Activity",
    "Video Status",
    "Published Video Link",
    "Kanchan Notes",
]

ALL_PROJECTS_HEADERS = [
    "ID / Key",
    "Name",
    "Type",
    "Tier",
    "Showcase Ready?",
    "Location",
    "Local Path",
    "GitHub URL",
    "Visibility",
    "Primary Language / Stack",
    "Commits / Size",
    "Last Updated",
    "What It Does (Summary)",
    "Skills & Engineering Depth",
    "Video Walkthrough Idea",
    "Video Status",
    "Video / Post URL",
    "Notes",
]

TEMPLATES_HEADERS = [
    "Template Key",
    "Name",
    "Category",
    "Source Location",
    "File / Folder Path",
    "Format / Tech",
    "What It Automates / Does",
    "Showcase Angle (How to Demo What You Built)",
    "Last Modified",
    "Showcase Status",
    "Notes",
]

SYNC_LOG_HEADERS = [
    "Timestamp (IST)",
    "Mode",
    "GitHub Repos Scanned",
    "Local Projects Scanned",
    "Templates Scanned",
    "All Projects Rows",
    "Top Picks Rows",
    "New Items Detected",
    "Summary",
]


def find_gsheets_bin() -> str:
    found = shutil.which("gsheets")
    if found:
        return found
    shims = sorted(glob.glob(str(Path.home() / ".gemini/antigravity/plugin_cli_shims/*/gsheets")))
    if shims:
        return shims[0]
    raise FileNotFoundError("gsheets CLI not found in PATH or plugin_cli_shims")


GSHEETS_BIN = find_gsheets_bin()


def run_gsheets(args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run([GSHEETS_BIN, *args], capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"gsheets {' '.join(args)} failed: {proc.stderr or proc.stdout}")
    return proc


def get_gh_token() -> str | None:
    try:
        cred = subprocess.check_output(
            ["git", "credential-osxkeychain", "get"],
            input="protocol=https\nhost=github.com\n",
            text=True,
            stderr=subprocess.DEVNULL,
        )
        for line in cred.splitlines():
            if line.startswith("password="):
                return line.split("=", 1)[1].strip()
    except Exception:
        return None
    return None


def fetch_github_repos() -> list[dict[str, Any]]:
    token = get_gh_token()
    if not token:
        return []

    def gh_get(url: str) -> Any:
        proc = subprocess.run(
            ["curl", "-sS", "-f", "-K", "-", url],
            input=(
                f'header = "Authorization: token {token}"\n'
                'header = "Accept: application/vnd.github+json"\n'
                'header = "User-Agent: antigravity-showcase-sync"\n'
            ),
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(proc.stdout)

    repos: list[dict[str, Any]] = []
    page = 1
    while True:
        batch = gh_get(
            f"https://api.github.com/user/repos?per_page=100&affiliation=owner,collaborator,organization_member&sort=updated&page={page}"
        )
        if not batch:
            break
        repos.extend(batch)
        page += 1
    return repos


def normalize_gh_remote(url: str) -> str:
    if not url:
        return ""
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url.strip(), re.I)
    return m.group(1).lower() if m else ""


def inspect_local_dir(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "name": path.name.strip(),
        "raw_name": path.name,
        "path": str(path),
        "is_symlink": path.is_symlink(),
        "resolved": str(path.resolve()) if path.is_symlink() else str(path),
        "has_git": (path / ".git").exists(),
        "remote": "",
        "remote_slug": "",
        "last_date": dt.datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d"),
        "commit_count": 0,
        "stack_hints": [],
        "readme_summary": "",
        "files": [],
    }
    if info["has_git"]:
        try:
            remote = subprocess.check_output(
                ["git", "-C", str(path), "remote", "get-url", "origin"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            info["remote"] = remote
            info["remote_slug"] = normalize_gh_remote(remote)
        except Exception:
            pass
        try:
            cdate = subprocess.check_output(
                ["git", "-C", str(path), "log", "-1", "--format=%cs"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            if cdate:
                info["last_date"] = cdate
            cnt = subprocess.check_output(
                ["git", "-C", str(path), "rev-list", "--count", "HEAD"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            info["commit_count"] = int(cnt)
        except Exception:
            pass

    try:
        entries = sorted([p.name for p in path.iterdir() if not p.name.startswith(".")])
        info["files"] = entries[:25]
    except Exception:
        entries = []

    hints: list[str] = []
    if (path / "package.json").exists():
        try:
            pkg = json.loads((path / "package.json").read_text(errors="ignore"))
            deps = list((pkg.get("dependencies") or {}).keys()) + list((pkg.get("devDependencies") or {}).keys())
            for k in ["next", "react", "express", "three", "remotion", "tailwindcss", "zod", "prisma", "mongoose"]:
                if any(k in d.lower() for d in deps):
                    hints.append(k)
            if not hints:
                hints.append("Node.js")
        except Exception:
            hints.append("Node.js")
    if (path / "pyproject.toml").exists() or any(f.endswith(".py") for f in entries):
        hints.append("Python")
    if any(f.endswith(".xcodeproj") for f in entries) or any(f.endswith(".swift") for f in entries):
        hints.append("Swift / Xcode")
    if any(f.endswith(".m") for f in entries):
        hints.append("Objective-C")
    if (path / "src").exists() and any((path / "src").glob("*.c")):
        hints.append("C11")
    if (path / "SKILL.md").exists():
        hints.append("Agent Skill")
    info["stack_hints"] = hints

    for fn in ["README.md", "readme.md", "SKILL.md", "BRIEF.md"]:
        fp = path / fn
        if fp.exists() and fp.is_file():
            lines = [
                re.sub(r"^[#>*\-\s]+", "", l).strip()
                for l in fp.read_text(errors="ignore").splitlines()
                if l.strip() and not l.strip().startswith("<!--") and not l.strip().startswith("---")
            ]
            # Skip badge lines
            clean = [l for l in lines if not l.startswith("[![") and not l.startswith("<p ") and not l.startswith("<img")]
            info["readme_summary"] = " ".join(clean[:2])[:260]
            break
    return info


def classify_github_repo(rp: dict[str, Any], enrich: dict[str, Any]) -> dict[str, str]:
    key = f"repo:{rp['full_name']}"
    if key in enrich["projects"]:
        e = enrich["projects"][key]
        return {
            "name": e["name"],
            "type": e["type"],
            "tier": e["tier"],
            "showcase_ready": e["showcase_ready"],
            "stack": e["stack"],
            "summary": e["summary"],
            "skills": e["engineering_proof"],
            "walkthrough": e["walkthrough_hook"],
        }

    name = rp["name"]
    lang = rp.get("language") or "Markdown / Config"
    desc = (rp.get("description") or "").strip()
    is_fork = bool(rp.get("fork"))
    is_priv = bool(rp.get("private"))

    if is_fork:
        return {
            "name": name,
            "type": "OSS Fork / Reference",
            "tier": "Tier 4 - Learning / Archive / Fork",
            "showcase_ready": "Archive / Fork",
            "stack": lang,
            "summary": desc or f"Forked open-source repository ({rp['full_name']}).",
            "skills": "Open-source exploration / reference",
            "walkthrough": "Only showcase if highlighting specific PRs or customizations.",
        }

    learning_names = {
        "C-Programs", "numpy-notes", "Axios-API-Fetching", "Mern-Learning-Phase",
        "From-Validation", "Weather-APP", "Real_Time-Weather-App", "Authenticator-Form",
        "Authentication", "Stripe-Clone", "Resturent", "Movie-Website", "url-shortner",
        "mern-task-manager", "Smart-Study-Scheduler-App", "Voice-Cooking-Assiatance",
        "demo-portfolio", "landing-page-assignment", "landing-page-assignment-backend",
        "no_name", "rawCode", "Due", "GyanPeCode", "kanchan-nath",
    }
    if name in learning_names:
        return {
            "name": name,
            "type": "Learning / Practice / Notes",
            "tier": "Tier 4 - Learning / Archive / Fork",
            "showcase_ready": "Archive / Fork",
            "stack": lang,
            "summary": desc or f"Practice project or notes repository ({lang}).",
            "skills": f"{lang} fundamentals & early practice",
            "walkthrough": "Skip standalone video; optionally show in a 'coding journey' montage.",
        }

    if name in {"Spark.E", "StudeQ"}:
        return {
            "name": name,
            "type": "Product Evolution / Docs Repo",
            "tier": "Tier 2 - Strong Showcase",
            "showcase_ready": "Yes - Ready",
            "stack": lang if name == "Spark.E" else "Architecture Docs / Markdown / CI",
            "summary": desc or (
                "Earlier StudeQ monorepo (1,256 commits) before StudeQ-App."
                if name == "Spark.E"
                else "StudeQ public documentation, roadmap, security policy, and architecture repository."
            ),
            "skills": "Long-horizon iteration, system architecture docs, CI/CD",
            "walkthrough": "Show alongside StudeQ-App to prove 1,200+ commit evolution and engineering docs.",
        }

    if name in {"job_frontend", "job_backend", "jobflux"}:
        return {
            "name": name,
            "type": "Full-Stack Module",
            "tier": "Tier 3 - Utility / Tool",
            "showcase_ready": "Yes - Ready",
            "stack": lang,
            "summary": desc or "Split frontend/backend deployment module for Job-Portal / JobFlux.",
            "skills": "Decoupled Vercel frontend/backend deployment",
            "walkthrough": "Show together with Job-Portal.",
        }

    if name in {"nexus-trial", "nexus-gateway", "weather-gpt-trial", "PhenoScan", "temp-coding", "portfolio", "kanchan-nath.github.io", "Dashboard", "Know_Myself", "claude-memory-extension-local-backup"}:
        return {
            "name": name,
            "type": "Prototype / Portfolio / Mirror",
            "tier": "Tier 3 - Utility / Tool",
            "showcase_ready": "Private / Internal" if is_priv else "Needs Polish / Demo",
            "stack": lang,
            "summary": desc or f"{'Private' if is_priv else 'Public'} repository ({rp['full_name']}).",
            "skills": f"{lang} engineering & prototyping",
            "walkthrough": "Bundle into a quick tour or combine with flagship repo.",
        }

    return {
        "name": name,
        "type": "Repository",
        "tier": "Tier 3 - Utility / Tool",
        "showcase_ready": "Private / Internal" if is_priv else "Needs Polish / Demo",
        "stack": lang,
        "summary": desc or f"GitHub repository {rp['full_name']} ({lang}).",
        "skills": f"{lang}",
        "walkthrough": f"Quick walkthrough of {name} architecture and code.",
    }


def classify_local_only(ld: dict[str, Any], source_group: str, enrich: dict[str, Any]) -> dict[str, str]:
    clean_name = ld["name"]
    key = f"local:{clean_name}"
    if key in enrich["projects"]:
        e = enrich["projects"][key]
        return {
            "name": e["name"],
            "type": e["type"],
            "tier": e["tier"],
            "showcase_ready": e["showcase_ready"],
            "stack": e["stack"],
            "summary": e["summary"],
            "skills": e["engineering_proof"],
            "walkthrough": e["walkthrough_hook"],
        }

    if source_group == "hackathons":
        return {
            "name": clean_name,
            "type": "Hackathon Brief / Planning",
            "tier": "Tier 4 - Learning / Archive / Fork",
            "showcase_ready": "Needs Polish / Demo",
            "stack": ", ".join(ld["stack_hints"]) or "Markdown Brief",
            "summary": ld["readme_summary"] or f"Hackathon planning brief ({clean_name}).",
            "skills": "Hackathon scoping & ideation",
            "walkthrough": "Planning folder only; build prototype before recording.",
        }

    if clean_name in {"eclipse-edit", "eclipse-resolve", "kinetic-resolve", "broll-8-remotion", "broll-8-long-form-videos"}:
        return {
            "name": clean_name,
            "type": "Video / Remotion Prototype",
            "tier": "Tier 3 - Utility / Tool",
            "showcase_ready": "Yes - Ready",
            "stack": ", ".join(ld["stack_hints"]) or "HTML / Remotion / Resolve",
            "summary": f"Code-generated motion graphics & Resolve edit prototype ({', '.join(ld['files'][:6])}).",
            "skills": "Programmatic video composition & DaVinci Resolve integration",
            "walkthrough": "Demo side-by-side HTML/Remotion code and final MP4 output.",
        }

    if clean_name in {"infinix_x666_tools", "B-Rolls", "project-showcase-tracker"}:
        summaries = {
            "infinix_x666_tools": "One-click Android USB-C ADB boost and thermal/RAM/storage health alert Bash script.",
            "B-Rolls": "Reusable YouTube B-Roll Director brief + style-review harness for 1–4s Veo/Flow clips.",
            "project-showcase-tracker": "Automated local + GitHub inventory scanner & Google Sheets daily syncer (this system!).",
        }
        return {
            "name": clean_name,
            "type": "Utility / Automation Tool",
            "tier": "Tier 3 - Utility / Tool",
            "showcase_ready": "Yes - Ready",
            "stack": ", ".join(ld["stack_hints"]) or "Bash / Python / Markdown",
            "summary": summaries.get(clean_name, ld["readme_summary"] or f"Local project in {source_group}."),
            "skills": "Scripting, automation, system tooling",
            "walkthrough": f"Quick 2-min build breakdown of {clean_name}.",
        }

    return {
        "name": clean_name,
        "type": "Local Project",
        "tier": "Tier 3 - Utility / Tool",
        "showcase_ready": "Needs Polish / Demo",
        "stack": ", ".join(ld["stack_hints"]) or "Mixed",
        "summary": ld["readme_summary"] or f"Local folder under {source_group} ({', '.join(ld['files'][:6])}).",
        "skills": ", ".join(ld["stack_hints"]) or "Software Engineering",
        "walkthrough": f"Inspect {clean_name} and demo core workflow.",
    }


def read_existing_sheet_map(sheet_id: str, tab_title: str, key_col: str, preserve_cols: list[str]) -> dict[str, dict[str, str]]:
    res = run_gsheets(["readonly", "read", sheet_id, f"{tab_title}!A1:Z500", "--json"], check=False)
    if res.returncode != 0 or not res.stdout.strip():
        return {}
    try:
        rows = json.loads(res.stdout)
    except Exception:
        return {}
    if not isinstance(rows, list) or len(rows) < 2:
        return {}
    headers = [str(h).strip() for h in rows[0]]
    if key_col not in headers:
        return {}
    k_idx = headers.index(key_col)
    col_indices = {c: headers.index(c) for c in preserve_cols if c in headers}
    saved: dict[str, dict[str, str]] = {}
    for row in rows[1:]:
        if k_idx >= len(row):
            continue
        k = str(row[k_idx]).strip()
        if not k:
            continue
        saved[k] = {
            c: (str(row[idx]).strip() if idx < len(row) else "")
            for c, idx in col_indices.items()
        }
    return saved


def collect_inventory(cfg: dict[str, Any], enrich: dict[str, Any], include_macbook_dirs: bool = False) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    repos = fetch_github_repos()
    repo_by_slug: dict[str, dict[str, Any]] = {rp["full_name"].lower(): rp for rp in repos}

    skip_dirs = set(cfg.get("skip_dirs", []))
    skip_prefixes = tuple(cfg.get("skip_dir_prefixes", []))

    local_dirs: list[tuple[str, dict[str, Any]]] = []
    seen_resolved: set[str] = set()

    scan_groups = ["coding", "hackathons", "scratch"]
    if include_macbook_dirs:
        scan_groups.extend(["desktop", "downloads"])

    for group_key in scan_groups:
        root = Path(cfg["scan_paths"][group_key]).expanduser()
        if not root.exists():
            continue
        for entry in sorted(root.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            if entry.name in skip_dirs or entry.name.startswith(skip_prefixes):
                continue
            if group_key == "coding" and entry.name == "hackathons":
                continue
            if group_key == "downloads":
                # Include only coding/skill folders in Downloads (e.g. flow-omni-broll)
                has_code = any(
                    (entry / marker).exists()
                    for marker in ["SKILL.md", "package.json", "pyproject.toml", ".git", "README.md"]
                )
                if not has_code:
                    continue
            resolved = str(entry.resolve())
            if resolved in seen_resolved:
                continue
            seen_resolved.add(resolved)
            local_dirs.append((group_key, inspect_local_dir(entry)))

    # Match local folders to GitHub repos
    alias_local_to_repo = {
        "now_myself": "kanchan-nath/know_about_me",
        "interactup-nexus-national-hackathon-interactup 2.0": "kanchan-nath/interactup-nexus",
        "notion-outreach-pipelines": "kanchan-nath/automation",
        "claude-code-skills": "kanchan-nath/claude-code-skills",
    }

    matched_repo_slugs: set[str] = set()
    unified_projects: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for group_key, ld in local_dirs:
        slug = ld["remote_slug"] or alias_local_to_repo.get(ld["name"].lower(), "")
        if slug and slug in repo_by_slug:
            rp = repo_by_slug[slug]
            key = f"repo:{rp['full_name']}"
            if key in seen_keys:
                continue
            seen_keys.add(key)
            matched_repo_slugs.add(slug)
            meta = classify_github_repo(rp, enrich)
            commits_str = f"{ld['commit_count']} commits / {rp['size']} KB" if ld["commit_count"] else f"{rp['size']} KB"
            unified_projects.append({
                "key": key,
                "name": meta["name"],
                "type": meta["type"],
                "tier": meta["tier"],
                "showcase_ready": meta["showcase_ready"],
                "location": "Local + GitHub",
                "local_path": ld["path"],
                "github_url": rp["html_url"],
                "visibility": "Private" if rp["private"] else "Public",
                "stack": meta["stack"],
                "commits_size": commits_str,
                "last_updated": max(ld["last_date"], (rp.get("pushed_at") or "")[:10]),
                "summary": meta["summary"],
                "skills": meta["skills"],
                "walkthrough": meta["walkthrough"],
            })
        elif slug and slug == "browser-use/video-use":
            key = "local:video-use"
            if key in seen_keys:
                continue
            seen_keys.add(key)
            unified_projects.append({
                "key": key,
                "name": "video-use (Upstream OSS Clone)",
                "type": "OSS Upstream / Reference",
                "tier": "Tier 4 - Learning / Archive / Fork",
                "showcase_ready": "Archive / Fork",
                "location": "Local + Upstream GitHub",
                "local_path": ld["path"],
                "github_url": ld["remote"],
                "visibility": "Public",
                "stack": "Python, Manim, FFmpeg",
                "commits_size": f"{ld['commit_count']} commits",
                "last_updated": ld["last_date"],
                "summary": "Cloned upstream browser-use/video-use repository used as reference & helper toolkit.",
                "skills": "Open-source integration (timeline_view.py, manim-video)",
                "walkthrough": "Upstream OSS repo — mention only as inspiration/dependency in Flow Studio video.",
            })
        else:
            key = f"local:{ld['name']}"
            if key in seen_keys:
                continue
            seen_keys.add(key)
            meta = classify_local_only(ld, group_key, enrich)
            unified_projects.append({
                "key": key,
                "name": meta["name"],
                "type": meta["type"],
                "tier": meta["tier"],
                "showcase_ready": meta["showcase_ready"],
                "location": f"Local Only ({group_key})",
                "local_path": ld["path"],
                "github_url": ld["remote"] or "-",
                "visibility": "Local",
                "stack": meta["stack"],
                "commits_size": f"{ld['commit_count']} commits" if ld["commit_count"] else f"{len(ld['files'])} items",
                "last_updated": ld["last_date"],
                "summary": meta["summary"],
                "skills": meta["skills"],
                "walkthrough": meta["walkthrough"],
            })

    # Add GitHub repos that don't have a local folder
    for rp in repos:
        slug = rp["full_name"].lower()
        if slug in matched_repo_slugs:
            continue
        key = f"repo:{rp['full_name']}"
        if key in seen_keys:
            continue
        seen_keys.add(key)
        meta = classify_github_repo(rp, enrich)
        unified_projects.append({
            "key": key,
            "name": meta["name"],
            "type": meta["type"],
            "tier": meta["tier"],
            "showcase_ready": meta["showcase_ready"],
            "location": "GitHub Only",
            "local_path": "-",
            "github_url": rp["html_url"],
            "visibility": "Private" if rp["private"] else "Public",
            "stack": meta["stack"],
            "commits_size": f"{rp['size']} KB",
            "last_updated": (rp.get("pushed_at") or "")[:10],
            "summary": meta["summary"],
            "skills": meta["skills"],
            "walkthrough": meta["walkthrough"],
        })

    # Preserve cached Desktop/Downloads local projects when running in --daily scope-safe mode
    if not include_macbook_dirs and MANIFEST_PATH.exists():
        try:
            prev_manifest = json.loads(MANIFEST_PATH.read_text())
            for prev_proj in prev_manifest.get("projects", []):
                if prev_proj.get("key") not in seen_keys and (
                    "Local Only (desktop)" in prev_proj.get("location", "")
                    or "Local Only (downloads)" in prev_proj.get("location", "")
                ):
                    seen_keys.add(prev_proj["key"])
                    unified_projects.append(prev_proj)
        except Exception:
            pass

    # Collect Templates & Custom Skills
    templates: list[dict[str, Any]] = []
    known_template_paths: set[str] = set()
    prev_tmpl_dates: dict[str, str] = {}
    if MANIFEST_PATH.exists():
        try:
            for pt in json.loads(MANIFEST_PATH.read_text()).get("templates", []):
                prev_tmpl_dates[pt["key"]] = pt.get("last_modified", "-")
        except Exception:
            pass
    for t in enrich.get("templates", []):
        p = Path(t["path"])
        is_protected_dir = any(part in ("Downloads", "Desktop") for part in p.parts)
        if is_protected_dir and not include_macbook_dirs:
            mtime = prev_tmpl_dates.get(t["key"], "-")
        else:
            exists = p.exists()
            mtime = dt.datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d") if exists else "-"
        known_template_paths.add(str(p))
        templates.append({
            "key": t["key"],
            "name": t["name"],
            "category": t["category"],
            "source_location": t["source_location"],
            "path": t["path"],
            "format": t["format"],
            "what_it_does": t["what_it_does"],
            "showcase_angle": t["showcase_angle"],
            "last_modified": mtime,
        })

    # Auto-discover any NEW .md template/agent files in ~/Downloads (only when --include-macbook-dirs / --init)
    dl_root = Path(cfg["scan_paths"]["downloads"]).expanduser()
    known_dl_names = {
        "Editorial_Kinetic_Grid_Master_Template.md",
        "FLOW_MUSIC_BGM_AGENT.md",
        "LightSaaS_2.5D_Script_to_Clips_Master_Template.md",
        "Motion_Reverse_Engineer_Agent.md",
        "README.md",
        "Reel_Kinetic_Cream_Black_Master_Template.md",
        "ScanBeforeEat — MVP Feature Checkpoint & Launch Readiness.md",
        "Script_to_Clips_Compiler_Agent.md",
        "book-study-agent.md",
        "greenscreen_director_output.md",
        "youtube-greenscreen-keyword-director.md",
    }
    if include_macbook_dirs and dl_root.exists():
        for f in sorted(dl_root.glob("*.md")):
            if f.name in known_dl_names:
                continue
            mtime = dt.datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d")
            templates.append({
                "key": f"tmpl:dl:{f.stem}",
                "name": f.stem.replace("_", " ").replace("-", " "),
                "category": "Video / AI Template (Auto-Detected)",
                "source_location": "~/Downloads",
                "path": str(f),
                "format": "Markdown Template / Agent Spec",
                "what_it_does": f"Auto-detected markdown template ({f.name}).",
                "showcase_angle": f"Walk through how {f.name} automates your workflow.",
                "last_modified": mtime,
            })

    # Auto-discover any NEW custom skills not in known custom or installed packs
    installed_packs = set(enrich.get("installed_skill_packs", []))
    known_custom_skills = {
        "Create_Linkedin_Post", "apply-qa", "broll-director", "enquiry-leak-outreach",
        "feed-me", "flow-broll-remotion", "flow-music-bgm-architect", "git-sync-loop",
        "gmaps-lead-extractor", "hackathon-winner", "iman-gadzhi-editor", "kanchan",
        "kanchan-backend-style", "kanchan-english-coach", "lead-audit-architect",
        "linkedin-orchestrator", "opportunity-finder", "outreach-closer",
        "publish-daily-blog", "publish-daily-blog-studeq", "resume-tailor",
        "sfx-bgm-architect", "shorts-script-writer", "skill-matcher",
        "sync-hackathons", "sync-internships", "update-claude-skills",
        "yt-long-script-writer",
    }
    skills_root = Path(cfg["scan_paths"]["skills"]).expanduser()
    if skills_root.exists():
        for sd in sorted(skills_root.iterdir()):
            if not sd.is_dir() or sd.name.startswith("."):
                continue
            if sd.name in installed_packs or sd.name in known_custom_skills:
                continue
            sk_file = sd / "SKILL.md"
            desc = ""
            if sk_file.exists():
                for line in sk_file.read_text(errors="ignore").splitlines()[:15]:
                    if line.startswith("description:"):
                        desc = line.split(":", 1)[1].strip().strip('"')
                        break
            mtime = dt.datetime.fromtimestamp(sd.stat().st_mtime).strftime("%Y-%m-%d")
            templates.append({
                "key": f"skill:{sd.name}",
                "name": sd.name,
                "category": "Custom Antigravity Skill (Auto-Detected)",
                "source_location": "~/.gemini/config/skills",
                "path": str(sd),
                "format": "SKILL.md" + (" + scripts/" if (sd / "scripts").exists() else ""),
                "what_it_does": desc or f"Custom skill {sd.name}.",
                "showcase_angle": f"Demo how /{sd.name} automates repeatable work.",
                "last_modified": mtime,
            })

    stats = {
        "github_repos": len(repos),
        "local_projects": len(local_dirs),
        "templates": len(templates),
        "unified_projects": len(unified_projects),
    }
    return unified_projects, templates, stats


def sort_tier_rank(tier: str) -> int:
    if tier.startswith("Tier 1"):
        return 1
    if tier.startswith("Tier 2"):
        return 2
    if tier.startswith("Tier 3"):
        return 3
    return 4


def sync_to_sheets(cfg: dict[str, Any], enrich: dict[str, Any], mode: str, apply_format: bool, include_macbook_dirs: bool) -> dict[str, Any]:
    sheet_id = cfg["spreadsheet_id"]
    projects, templates, stats = collect_inventory(cfg, enrich, include_macbook_dirs=include_macbook_dirs)

    # Read existing preserved columns
    saved_top = read_existing_sheet_map(
        sheet_id, cfg["sheets"]["top_picks"]["title"], "Project Name",
        ["Video Status", "Published Video Link", "Kanchan Notes"],
    )
    saved_all = read_existing_sheet_map(
        sheet_id, cfg["sheets"]["all_projects"]["title"], "ID / Key",
        ["Video Status", "Video / Post URL", "Notes"],
    )
    saved_tmpl = read_existing_sheet_map(
        sheet_id, cfg["sheets"]["templates"]["title"], "Template Key",
        ["Showcase Status", "Notes"],
    )

    # Build Top Video Picks from Tier 1 & Tier 2
    project_by_key = {p["key"]: p for p in projects}
    top_candidates: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
    for key, meta in enrich["projects"].items():
        if meta.get("tier") in ("Tier 1 - Flagship", "Tier 2 - Strong Showcase"):
            proj = project_by_key.get(key)
            if proj:
                top_candidates.append((int(meta.get("showcase_score", 7)), meta, proj))

    top_candidates.sort(key=lambda x: (-x[0], x[2]["last_updated"] == "", x[1]["name"]))

    top_rows: list[list[Any]] = [TOP_PICKS_HEADERS]
    for rank, (score, meta, proj) in enumerate(top_candidates, start=1):
        prev = saved_top.get(meta["name"], {})
        top_rows.append([
            rank,
            meta["tier"],
            f"{score}/10",
            meta["name"],
            meta.get("category", proj["type"]),
            f"{proj['location']} ({proj['visibility']})",
            proj["local_path"],
            proj["github_url"],
            meta["stack"],
            meta["engineering_proof"],
            meta["walkthrough_hook"],
            meta.get("demo_flow", ""),
            proj["last_updated"],
            prev.get("Video Status") or "Not Recorded",
            prev.get("Published Video Link", ""),
            prev.get("Kanchan Notes", ""),
        ])

    # Sort All Projects by Tier -> Last Updated desc -> Name
    projects.sort(key=lambda p: (sort_tier_rank(p["tier"]), p["last_updated"] or "0000-00-00"), reverse=False)
    projects.sort(key=lambda p: (sort_tier_rank(p["tier"]), -(int(p["last_updated"].replace("-", "")) if re.match(r"^\d{4}-\d{2}-\d{2}$", p["last_updated"]) else 0), p["name"].lower()))

    all_rows: list[list[Any]] = [ALL_PROJECTS_HEADERS]
    new_projects_count = 0
    for p in projects:
        if p["key"] not in saved_all:
            new_projects_count += 1
        prev = saved_all.get(p["key"], {})
        all_rows.append([
            p["key"],
            p["name"],
            p["type"],
            p["tier"],
            p["showcase_ready"],
            p["location"],
            p["local_path"],
            p["github_url"],
            p["visibility"],
            p["stack"],
            p["commits_size"],
            p["last_updated"],
            p["summary"],
            p["skills"],
            p["walkthrough"],
            prev.get("Video Status") or "Not Recorded",
            prev.get("Video / Post URL", ""),
            prev.get("Notes", ""),
        ])

    tmpl_rows: list[list[Any]] = [TEMPLATES_HEADERS]
    new_templates_count = 0
    for t in templates:
        if t["key"] not in saved_tmpl:
            new_templates_count += 1
        prev = saved_tmpl.get(t["key"], {})
        tmpl_rows.append([
            t["key"],
            t["name"],
            t["category"],
            t["source_location"],
            t["path"],
            t["format"],
            t["what_it_does"],
            t["showcase_angle"],
            t["last_modified"],
            prev.get("Showcase Status") or "Not Recorded",
            prev.get("Notes", ""),
        ])

    # Clear existing ranges cleanly
    for tab in [cfg["sheets"]["top_picks"]["title"], cfg["sheets"]["all_projects"]["title"], cfg["sheets"]["templates"]["title"]]:
        run_gsheets(["mutate", "clear", sheet_id, f"{tab}!A1:Z500"], check=False)

    # Batch write all 3 main tabs + Sync Log header if init
    ops: list[dict[str, Any]] = [
        {
            "op": "write",
            "range": f"{cfg['sheets']['top_picks']['title']}!A1",
            "data": top_rows,
            "value_input": "USER_ENTERED",
        },
        {
            "op": "write",
            "range": f"{cfg['sheets']['all_projects']['title']}!A1",
            "data": all_rows,
            "value_input": "USER_ENTERED",
        },
        {
            "op": "write",
            "range": f"{cfg['sheets']['templates']['title']}!A1",
            "data": tmpl_rows,
            "value_input": "USER_ENTERED",
        },
    ]

    now_ist = dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
    sync_log_title = cfg["sheets"]["sync_log"]["title"]
    existing_log = run_gsheets(["readonly", "read", sheet_id, f"{sync_log_title}!A1:I5", "--json"], check=False)
    has_log_header = False
    if existing_log.returncode == 0 and existing_log.stdout.strip():
        try:
            parsed = json.loads(existing_log.stdout)
            has_log_header = isinstance(parsed, list) and len(parsed) >= 1 and parsed[0] and parsed[0][0] == SYNC_LOG_HEADERS[0]
        except Exception:
            pass

    new_total = new_projects_count + new_templates_count
    log_row = [
        now_ist,
        mode,
        stats["github_repos"],
        stats["local_projects"],
        stats["templates"],
        len(all_rows) - 1,
        len(top_rows) - 1,
        new_total,
        f"Synced {len(all_rows)-1} projects/repos, {len(top_rows)-1} top video picks, {len(tmpl_rows)-1} templates/skills.",
    ]
    if not has_log_header:
        ops.append({
            "op": "write",
            "range": f"{sync_log_title}!A1",
            "data": [SYNC_LOG_HEADERS, log_row],
            "value_input": "USER_ENTERED",
        })
    else:
        ops.append({
            "op": "append",
            "range": f"{sync_log_title}!A1",
            "data": [log_row],
            "value_input": "USER_ENTERED",
        })

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
        json.dump(ops, tf)
        ops_path = tf.name

    try:
        run_gsheets(["mutate", "batch", sheet_id, "-f", ops_path])
    finally:
        Path(ops_path).unlink(missing_ok=True)

    if apply_format:
        format_tabs(sheet_id, cfg, len(top_rows), len(all_rows), len(tmpl_rows))

    # Save local manifest snapshot
    manifest = {
        "updated_at_ist": now_ist,
        "spreadsheet_id": sheet_id,
        "spreadsheet_url": cfg["spreadsheet_url"],
        "stats": stats,
        "top_picks_count": len(top_rows) - 1,
        "all_projects_count": len(all_rows) - 1,
        "templates_count": len(tmpl_rows) - 1,
        "new_projects_detected": new_projects_count,
        "new_templates_detected": new_templates_count,
        "projects": projects,
        "templates": templates,
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2))

    return {
        "updated_at_ist": now_ist,
        "spreadsheet_url": cfg["spreadsheet_url"],
        "top_picks_count": len(top_rows) - 1,
        "all_projects_count": len(all_rows) - 1,
        "templates_count": len(tmpl_rows) - 1,
        "new_projects_detected": new_projects_count,
        "new_templates_detected": new_templates_count,
    }


def format_tabs(sheet_id: str, cfg: dict[str, Any], top_n: int, all_n: int, tmpl_n: int) -> None:
    specs = [
        (cfg["sheets"]["top_picks"]["id"], len(TOP_PICKS_HEADERS), top_n, [
            (0, 1, 55), (1, 2, 165), (2, 3, 95), (3, 4, 220), (4, 5, 175), (5, 6, 160),
            (6, 7, 230), (7, 8, 250), (8, 9, 250), (9, 10, 320), (10, 11, 320), (11, 12, 340),
            (12, 13, 110), (13, 14, 130), (14, 15, 200), (15, 16, 220),
        ]),
        (cfg["sheets"]["all_projects"]["id"], len(ALL_PROJECTS_HEADERS), all_n, [
            (0, 1, 220), (1, 2, 210), (2, 3, 170), (3, 4, 180), (4, 5, 140), (5, 6, 150),
            (6, 7, 230), (7, 8, 250), (8, 9, 90), (9, 10, 220), (10, 11, 130), (11, 12, 110),
            (12, 13, 320), (13, 14, 280), (14, 15, 290), (15, 16, 130), (16, 17, 200), (17, 18, 200),
        ]),
        (cfg["sheets"]["templates"]["id"], len(TEMPLATES_HEADERS), tmpl_n, [
            (0, 1, 220), (1, 2, 230), (2, 3, 190), (3, 4, 180), (4, 5, 260), (5, 6, 200),
            (6, 7, 320), (7, 8, 340), (8, 9, 110), (9, 10, 130), (10, 11, 220),
        ]),
        (cfg["sheets"]["sync_log"]["id"], len(SYNC_LOG_HEADERS), 10, [
            (0, 1, 160), (1, 2, 90), (2, 3, 140), (3, 4, 150), (4, 5, 140),
            (5, 6, 130), (6, 7, 120), (7, 8, 130), (8, 9, 360),
        ]),
    ]
    for sid, ncols, nrows, widths in specs:
        run_gsheets(["mutate", "freeze", sheet_id, "--sheet-id", str(sid), "--rows", "1"], check=False)
        run_gsheets([
            "mutate", "format", sheet_id, "--sheet-id", str(sid),
            "--start-row", "0", "--end-row", "1", "--start-col", "0", "--end-col", str(ncols),
            "--bold", "--bg-color", "#0F172A", "--fg-color", "#FFFFFF", "--align", "LEFT", "--wrap",
        ], check=False)
        run_gsheets([
            "mutate", "format", sheet_id, "--sheet-id", str(sid),
            "--start-row", "1", "--end-row", str(max(nrows, 2)), "--start-col", "0", "--end-col", str(ncols),
            "--wrap", "--align", "LEFT",
        ], check=False)
        for sc, ec, px in widths:
            run_gsheets([
                "mutate", "set-col-width", sheet_id, "--sheet-id", str(sid),
                "--start-col", str(sc), "--end-col", str(ec), "--pixels", str(px),
            ], check=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync Kanchan's projects, GitHub repos, and video templates to Google Sheets.")
    parser.add_argument("--init", action="store_true", help="Initial full sync + formatting (includes Desktop/Downloads).")
    parser.add_argument("--daily", action="store_true", help="Daily scheduled incremental sync (Coding, .gemini, GitHub only).")
    parser.add_argument("--include-macbook-dirs", action="store_true", help="Also scan ~/Desktop and ~/Downloads (requires /kanchan unlock).")
    parser.add_argument("--format", action="store_true", help="Apply sheet header/column formatting.")
    args = parser.parse_args()

    cfg = json.loads(CONFIG_PATH.read_text())
    enrich = json.loads(ENRICH_PATH.read_text())
    mode = "init" if args.init else ("daily" if args.daily else "manual")
    include_macbook_dirs = bool(args.init or args.include_macbook_dirs)
    result = sync_to_sheets(cfg, enrich, mode=mode, apply_format=args.init or args.format, include_macbook_dirs=include_macbook_dirs)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
