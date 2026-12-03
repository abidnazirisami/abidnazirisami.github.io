Regenerate Bugs Page
---------------------

When you update the CSVs in `bugs/`, regenerate the page:

1. Ensure Python 3 is installed.
2. If `bugs/rq3_bugs_reported.csv` changed, split it into the per-application CSVs first:

       python3 scripts/split_rq3_bugs.py

   A report marked `Fixed=yes` there is listed as Fixed. `rq3_bugs_reported.csv` is the paper's snapshot, so statuses that changed on the tracker afterwards go in `bugs/status_updates.csv` (one row per issue link); the script applies them on top.

   It writes `Agentic-PBT` in the `tool` column. The model behind each run stays in the `Model` column of `rq3_bugs_reported.csv`.

3. Run the generator:

       python3 scripts/generate_bugs_page.py

4. Preview locally:

       bash scripts/serve_locally.sh

The output is written to `bugs.md` at the repo root and published at `/bugs/`. The generator also rewrites `bugs/Reported_Bugs_Complete.xlsx` and `scripts/google_apps_script.js` (this step needs `openpyxl` and is skipped without it) and `_data/bug_stats.json`.

Both scripts are safe to rerun: with unchanged CSVs they reproduce the same files, apart from the "Last updated" time.

Issue titles come from `bugs/titles.json`, which is committed. The scripts add to it whenever `bugs_data/` holds newer titles (see the next section), so a clone without `bugs_data/` still produces the full page. A new GitHub issue shows its CSV note as the title until you fetch its details once.

Homepage Reported Bugs Section
------------------------------

The Reported Bugs section of the homepage reads `_data/bug_stats.json`, which holds the counts per system and per domain. The generator above rewrites it. To refresh only this file, without touching `bugs.md`, run:

    python3 scripts/generate_bug_stats.py

The applications, their names, categories and homepage domains are listed in `bugs/apps.json`, which every bug script reads. An entry whose CSV does not exist yet is skipped. To add an application, add an entry there and create its CSV.

Add New GitHub Issues
---------------------

To add the issues that `jiren-the-gray` opened on GitHub and that the site does not list yet:

    python3 scripts/sync_github_issues.py --dry-run   # list what would be added
    python3 scripts/sync_github_issues.py             # add them and regenerate the page

An issue counts as listed when its link appears in any CSV under `bugs/`. Each new issue is appended to the CSV of its application. A repository that `bugs/apps.json` does not list gets a new entry in the domain "Other systems"; give it a proper name, category and domain afterwards. The `tool` column gets the project named in the issue (Agentic-PBT, Centaur, FlashFuzz, Greyfox or RBFuzzer), or `Ongoing Project` when the issue names none. Status: open is Pending (Confirmed with a `triaged`, `accepted` or `confirmed` label), closed as completed is Fixed, closed as not planned or duplicate is Rejected. An issue that `jiren-the-gray` closed itself is listed in the output but not added.

The script changes only new rows. A status change of a listed issue still goes in `bugs/status_updates.csv` or the CSV. `split_rq3_bugs.py` keeps the added rows, and replaces an `Ongoing Project` row when `rq3_bugs_reported.csv` lists the same link.

A token is optional; the script uses the first `GITHUB_TOKEN` that GitHub accepts, from `--token`, `.env` or the environment, in that order. Without one, GitHub allows 60 requests an hour, and the script spends one per closed issue on its first run (answers are cached in `bugs_data/closed_by.json`). Pass `--user` for another account.

Fetch GitHub Issue Details
--------------------------

To fetch or update local cached details of GitHub issues and pull requests (for offline LLM agent review):

1. Set your token: `export GITHUB_TOKEN="<your_token>"` (or pass `--token <your_token>`).
2. Run the script:

   ```bash
   python3 scripts/fetch_issue_details.py
   ```

   Options:
   - `--force`: Force refresh all issue details bypassing ETag cache.
   - `--csv <name.csv>`: Process only a specific CSV file (e.g. `--csv pytorch.csv`).
   - `--limit <N>`: Limit number of issues to fetch per CSV.
   - `--no-comments`: Skip fetching issue comments.
   - `--no-pr`: Skip fetching pull request details.

All issue data is cached under `bugs_data/` (gitignored), including `bugs_data/summary.json` for rapid agent inspection.

Update Google Sheet
--------------------

To update your Google Sheet (`https://docs.google.com/spreadsheets/d/1r03ajIybbPeLBqHdxbD54Qghwoy8NjL2weeh89vX7wM/edit`):

### Option A: 1-Click Google Apps Script (Fastest, no installation)
1. Open your sheet: https://docs.google.com/spreadsheets/d/1r03ajIybbPeLBqHdxbD54Qghwoy8NjL2weeh89vX7wM/edit
2. Click **Extensions > Apps Script**.
3. Replace the contents of `Code.gs` with [scripts/google_apps_script.js](file:///home/mnaziri/Documents/Personal/abidnazirisami.github.io/scripts/google_apps_script.js).
4. Click **Save** (floppy icon) and then **Run**.
5. All 11 application sheets will be automatically created and populated!

### Option B: Upload Master Excel Workbook
1. Open the sheet and click **File > Import > Upload**.
2. Select [bugs/Reported_Bugs_Complete.xlsx](file:///home/mnaziri/Documents/Personal/abidnazirisami.github.io/bugs/Reported_Bugs_Complete.xlsx).
3. Select **Replace spreadsheet** or **Insert new sheet(s)**.

### Option C: Python Script (with Google Credentials)
Run:
```bash
python3 scripts/update_google_sheet.py --credentials path/to/service_account.json
# or
python3 scripts/update_google_sheet.py --token "<oauth_access_token>"
```

