# Project Showcase & Video Walkthrough Tracker

Automated local + GitHub project inventory and video walkthrough planner synced to Google Sheets.

## Google Sheet
- **URL:** https://docs.google.com/spreadsheets/d/129cT4I9xpB7WpLmHltEsSJzdG-OfY4fO_-z1MCX4arw/edit
- **Tabs:**
  1. `Top Video Picks` — Curated Tier 1 & Tier 2 builds ranked by showcase score, with engineering proof, walkthrough hooks, and demo flow.
  2. `All Projects & Repos` — Deduplicated inventory across `~/Coding`, `~/Coding/hackathons`, `~/Desktop`, `~/.gemini/antigravity/scratch`, `~/Downloads`, and GitHub (public + private).
  3. `Video & AI Templates` — Dedicated index of video editing Master Templates, Remotion/HyperFrames prototypes, Resolve/Audio pipelines, and custom Antigravity skills.
  4. `Sync Log` — Timestamped IST log of every sync run.

## Manual Columns Preserved Across Every Sync
The daily automation never overwrites your progress columns:
- `Top Video Picks`: `Video Status`, `Published Video Link`, `Kanchan Notes`
- `All Projects & Repos`: `Video Status`, `Video / Post URL`, `Notes`
- `Video & AI Templates`: `Showcase Status`, `Notes`

## Run Manually
```bash
# Daily incremental sync (Coding, ~/.gemini, GitHub; preserves Desktop/Downloads cache)
python3 /Users/kanchannath/Coding/project-showcase-tracker/sync_showcase.py --daily

# Full MacBook scan including ~/Desktop and ~/Downloads (use in a /kanchan unlocked session)
python3 /Users/kanchannath/Coding/project-showcase-tracker/sync_showcase.py --include-macbook-dirs
```

Pass `--format` to re-apply header styling, frozen rows, and column widths.
