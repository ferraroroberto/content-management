# Notion Automation Tools

This folder contains a comprehensive collection of Python scripts for reading and writing the content calendar in Notion.

## 🚀 Overview

- **notion_update.py** updates the calendar's rows with the day's numbers from Supabase, as a step of the daily reporting run
- **editorial.py** and **_client.py** are the shared helpers every calendar job reads and writes with
- **calendar_store.py** holds the clients for the [two stores](#where-the-calendar-lives-notionstore), and **store_compare.py** compares them
- **add_editorial_dates.py** and **next_relation_check.py** are run [by hand](#-manual-tools-not-pipeline-steps)

## 📋 Prerequisites

- Python 3.7+
- Notion API token
- PostgreSQL database (Supabase)
- Required Python packages (see requirements)

## 🔧 Installation

1. Install required packages:
```bash
./.venv/Scripts/python.exe -m pip install notion-client psycopg2-binary pandas python-dotenv requests
```

2. Configure your environment:
   - Fill in the `db_*` values of the repo root's `.env` (copy it from `.env.example`) —
     this module reuses the DB connection helper of the `tools/reporting/process`
     pipeline (see its README), so it shares that pipeline's credentials
   - Update `config/config.json` with your Notion API token and database settings

## ⚙️ Configuration

### config.json Structure

```json
{
  "notion": {
    "api_token": "your-notion-api-token",
    "databases": [
      {
        "id": "database-id",
        "name": "database-name"
      }
    ],
    "update_fields_followers": ["field1", "field2"],
    "update_fields_posts": ["field3", "field4"],
    "update_field_mapping_followers": {
      "notion_field": "supabase_table.field"
    },
    "update_field_mapping_posts": {
      "notion_field": "supabase_table.field"
    }
  },
  "supabase": {
    "posts_table": "posts",
    "profile_table": "profile"
  }
}
```

### Where the calendar lives: `notion.store`

One setting for every job that reads or writes the calendar: reporting, planning and the comment scrape. `calendar_store.py` holds the clients; `init_notion_client` gives the one the setting names, so no job knows which store it has.

- `notion` (the default): Notion alone.
- `both`: Notion answers and is written first, and each write is repeated in the local data service. A local table that is silent or refuses is logged and never stops a job. Text typed in Notion and new day rows reach the table only with the service's own import.
- `table`: the local data service alone. It needs the service's client and its address and token ([start-here](../../../docs/start-here.md)).

`store_compare.py` compares the daily numbers of the two stores and writes one line per day to `results/reporting/calendar-store-comparison.jsonl`, with the names of the fields that differ and never a value. With `both`, the daily reporting run does it after its own writes. `--explain DAY --cause "..."` writes down why a day differs.

`tools/planning/store_schedules.py` builds each planner's schedule from both stores, without a browser and without a write, and compares them. `--any-row` takes a week that is already unticked.

## 🛠️ Tools Documentation

### notion_update.py

Updates specific Notion database entries with data from Supabase based on date matching.

**Usage:**
```bash
./.venv/Scripts/python.exe -m tools.reporting.notion.notion_update YYYYMMDD [--debug] [--database-id DATABASE_ID] [-y|--yes]
```

**Arguments:**
- `YYYYMMDD`: Target date for updates (required)
- `--debug`: Enable debug logging
- `--database-id`: Override database ID from config
- `-y`, `--yes`: Auto-confirm the update prompt (skip the "Press Enter to continue" wait) — the flag that makes this step runnable unattended

**Example:**
```bash
./.venv/Scripts/python.exe -m tools.reporting.notion.notion_update 20240115 --debug
```

**Features:**
- Updates posts fields from the previous day's Supabase data
- Updates follower fields from the current day's Supabase data
- Tracks all changes in a `notion_tracking` table
- Interactive confirmation before applying updates

## 🧰 Manual tools (not pipeline steps)

No pipeline orchestrator imports these. They are run on demand.

### add_editorial_dates.py — seed editorial-calendar rows

Creates any missing day-rows in the editorial DB for the **current + next
calendar month** (writing `day` / `date` / `DoW`). Idempotent — only missing
dates are added, so re-running is a no-op. Resolves the editorial DB and token
from `config.json` (`notion.api_token` + `notion.databases[0]`; column names
overridable via `notion.editorial_date_columns`). Run on demand from a console
or from the control-panel app's **📅 editorial** tab — both share this one code
path.

```bash
./.venv/Scripts/python.exe -m tools.reporting.notion.add_editorial_dates            # current + next month
./.venv/Scripts/python.exe -m tools.reporting.notion.add_editorial_dates --debug
./.venv/Scripts/python.exe -m tools.reporting.notion.add_editorial_dates --database-id <id>
```

### next_relation_check.py — read-only diagnostic preview

Read-only preview for the editorial DB's `next`-relation auto-fill: looks up the
row for a target date and the day after and prints what a real run *would* write.
**No Notion writes.** A manual sanity check, not a scheduled step.

```bash
./.venv/Scripts/python.exe -m tools.reporting.notion.next_relation_check            # today
./.venv/Scripts/python.exe -m tools.reporting.notion.next_relation_check 20260513   # explicit date
```

## 📈 Tracking and Logging

### Change Tracking

The `notion_update.py` script creates a `notion_tracking` table to log all field changes:

```sql
CREATE TABLE notion_tracking (
    id SERIAL PRIMARY KEY,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    notion_page_id TEXT NOT NULL,
    notion_field TEXT NOT NULL,
    notion_value_initial TEXT,
    notion_value_final TEXT
);
```

### Logging

All scripts use a centralized logging configuration with:
- Console output with emoji indicators
- Debug mode for detailed information
- Error tracking with descriptive messages

## 🚨 Common Issues and Solutions

### Issue: "No row found for date"
**Solution**: Ensure the Notion database has entries for the specified date. The date format should be YYYYMMDD.

### Issue: "Failed to connect to database"
**Solution**: Check your database credentials in the environment configuration and ensure the database is accessible.

## 🔧 Development

### Adding New Property Types

To support new Notion property types:

Update `extract_property_value()` in `tools/reporting/notion/_client.py`

### Extending Field Mappings

To add new field mappings for `notion_update.py`:

1. Update `update_fields_*` arrays in `config.json`
2. Add field mappings in `update_field_mapping_*` objects
3. Ensure Supabase tables have the required columns

## 📄 License

This project is part of the automation suite for personal/business use.

## 🆘 Support

For issues or questions, please check the logs first and ensure all configuration files are properly set up. The comprehensive logging system provides detailed information for troubleshooting.
