# Notion Automation Tools

This folder contains a comprehensive collection of Python scripts for automating various Notion database operations, including syncing with Supabase, updating database entries, analyzing database structures, and managing database relationships.

## 🚀 Overview

The Notion automation suite consists of five main tools:

1. **notion_update.py** - Updates Notion database entries with data from Supabase
2. **notion_supabase_sync.py** - Continuously syncs Notion databases to Supabase PostgreSQL
3. **notion_database_structure.py** - Analyzes and exports Notion database structures
4. **notion_database_list.py** - Lists and manages all Notion databases
5. **notion_unify_data.py** - Executes SQL to unify editorial data into consolidated tables

Database-relationship discovery is handled by the SQL auto-detector system —
see `setup_notion_relations_system.py` below. The old `notion_database_relations.py`
(JSON-file relation extractor feeding the now-removed Python relations creator)
and `notion_relations_python_setup.py` (a broken duplicate setup wrapper that
read a SQL file that never existed in this repo) are removed as stale/broken.

The folder also ships a handful of **one-time setup and manual diagnostic
scripts** that are *not* part of any pipeline orchestrator — see
[One-time setup & manual tools](#-one-time-setup--manual-tools-not-pipeline-steps)
below so they aren't mistaken for daily-suite steps.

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
    "poll_every": 300,
    "page_size": 100,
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

### notion_database_list.json

This file contains the list of Notion databases to sync. Each database entry includes:

```json
{
  "id": "database-id",
  "name": "database-name",
  "url": "notion-url",
  "replication": true,
  "supabase_table": "target_table_name"
}
```

Only databases with `"replication": true` will be synced to Supabase.

## 🛠️ Tools Documentation

### 1. notion_update.py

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

### 2. notion_supabase_sync.py

Continuously syncs Notion databases to Supabase PostgreSQL tables.

**Usage:**
```bash
./.venv/Scripts/python.exe -m tools.reporting.notion.notion_supabase_sync [--environment ENV] [--once] [--full-sync]
```

**Arguments:**
- `--environment`: Database environment (`local` or `cloud`, default: `cloud`)
- `--once`: Run sync once and exit (default: continuous)
- `--full-sync`: Force a full sync, ignoring last sync time
- `--config`: Path to custom configuration file
- `--database-list`: Path to custom database list file

**Example:**
```bash
# Run continuous sync
./.venv/Scripts/python.exe -m tools.reporting.notion.notion_supabase_sync

# Run once with full sync
./.venv/Scripts/python.exe -m tools.reporting.notion.notion_supabase_sync --once --full-sync

# Use local database
./.venv/Scripts/python.exe -m tools.reporting.notion.notion_supabase_sync --environment local
```

**Features:**
- Incremental sync based on last_edited_time
- Automatic table creation and schema updates
- Handles all Notion property types
- Rate limiting to respect Notion API limits
- Batch processing for efficient database updates

### 3. notion_database_structure.py

Analyzes Notion database structures and exports sample data.

**Usage:**
```bash
./.venv/Scripts/python.exe -m tools.reporting.notion.notion_database_structure [--debug]
```

**Arguments:**
- `--debug`: Enable debug logging

**Example:**
```bash
./.venv/Scripts/python.exe -m tools.reporting.notion.notion_database_structure --debug
```

**Features:**
- Extracts database schema with all property types
- Exports structure to JSON format
- Saves sample content (100 records) to CSV
- Only processes databases marked for replication
- Outputs to `database_sample/` directory

### 4. notion_database_list.py

Lists and manages all Notion databases, creating a comprehensive database inventory.

**Usage:**
```bash
./.venv/Scripts/python.exe -m tools.reporting.notion.notion_database_list [--config CONFIG_PATH] [--output OUTPUT_PATH]
```

**Arguments:**
- `--config`: Path to custom configuration file
- `--output`: Output JSON file path (default: `notion_database_list.json`)

**Example:**
```bash
./.venv/Scripts/python.exe -m tools.reporting.notion.notion_database_list --output notion_database_list.json
```

**Features:**
- Discovers all accessible Notion databases
- Normalizes database names for PostgreSQL compatibility
- Creates mapping between database IDs and table names
- Generates `notion_database_list.json` for sync operations
- Handles pagination for large numbers of databases

### 5. notion_unify_data.py

Executes SQL scripts to unify editorial data into consolidated tables.

**Usage:**
```bash
./.venv/Scripts/python.exe -m tools.reporting.notion.notion_unify_data [--debug]
```

**Arguments:**
- `--debug`: Enable debug logging

**Example:**
```bash
./.venv/Scripts/python.exe -m tools.reporting.notion.notion_unify_data --debug
```

**Features:**
- Reads SQL from `notion_unify_data.sql` file
- Executes consolidation queries on Supabase database
- Handles database connections and transactions
- Provides detailed logging of SQL execution
- Supports both local and cloud database environments

## 🧰 One-time setup & manual tools (not pipeline steps)

These scripts ship in this folder but are **not** imported by any pipeline
orchestrator (`tools/reporting/reporting_pipeline.py`, `tools/planning/planning_pipeline.py`,
`tools/newsletter/newsletter_pipeline.py`) and are **not** part of the daily/sync suite above. They
are run by hand — once when standing up the relations system, or ad hoc for a
quick check. Listed here so a reader can tell them apart from the suite tools.

### setup_notion_relations_system.py — one-time DB setup

Reads `setup_notion_relations_system.sql` (the relations-system core) and executes
it against Supabase to create the consolidated relations objects, then runs the
initialization function. Run once when provisioning the database; see the
companion `setup_notion_relations_system.md` for the SQL design.

```bash
./.venv/Scripts/python.exe -m tools.reporting.notion.setup_notion_relations_system [--debug]
```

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

## 📊 Database Sample Directory

The `database_sample/` directory contains exported database structures and sample content:

- **Structure files**: `*_structure.json` - Complete database schemas with property definitions
- **Content files**: `*_content.csv` - Sample data (100 records) from each database
- **Database coverage**: Includes articles, posts, newsletters, interactions, illustrations, and more

## 🔗 Database Sync Process

The sync process follows these steps:

1. **Database Discovery**: Reads `notion_database_list.json` for databases with `replication: true`
2. **Schema Detection**: Automatically detects Notion property types and creates appropriate PostgreSQL columns
3. **Data Transformation**: Converts Notion properties to PostgreSQL-compatible formats
4. **Incremental Updates**: Only syncs pages modified since last sync (unless `--full-sync` is used)
5. **Conflict Resolution**: Uses UPSERT operations to handle existing records

## 🗂️ Property Type Mapping

| Notion Type | PostgreSQL Type | Notes |
|-------------|-----------------|-------|
| title | text | Primary text content |
| rich_text | text | Formatted text |
| number | double precision | Numeric values |
| select | text | Single selection |
| multi_select | jsonb | Array of selections |
| date | timestamp with time zone | Date/datetime values |
| checkbox | boolean | True/false values |
| url | text | URL strings |
| email | text | Email addresses |
| phone_number | text | Phone numbers |
| formula | varies | Based on formula result |
| relation | jsonb | Array of related IDs |
| rollup | jsonb | Aggregated values |
| people | jsonb | Array of user IDs |
| files | jsonb | Array of file URLs |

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

### Issue: "Rate limit exceeded"
**Solution**: The sync script includes automatic rate limiting. If issues persist, increase the delay in `_notion_api_call()`.

### Issue: "Column type mismatch"
**Solution**: The sync script automatically handles type conversions. For persistent issues, check the source data format.

## 💡 Best Practices

1. **Test First**: Always run with `--debug` flag first to verify operations
2. **Backup Data**: Ensure database backups before running full syncs
3. **Monitor Logs**: Check logs regularly for warnings or errors
4. **Incremental Syncs**: Use incremental syncs for regular updates to minimize API calls
5. **Database List**: Keep `notion_database_list.json` updated with current database IDs
6. **Relationship Analysis**: Query the SQL auto-detector views (`setup_notion_relations_system.py`/`.sql`) to understand data dependencies
7. **Data Unification**: Run `notion_unify_data.py` after major sync operations to consolidate data

## 🔧 Development

### Adding New Property Types

To support new Notion property types:

1. Update `extract_property_value()` in `tools/reporting/notion/_client.py`
2. Add type mapping in `_get_postgres_type()`
3. Update the property type mapping table in this README

### Extending Field Mappings

To add new field mappings for `notion_update.py`:

1. Update `update_fields_*` arrays in `config.json`
2. Add field mappings in `update_field_mapping_*` objects
3. Ensure Supabase tables have the required columns

### Database Discovery Workflow

1. Run `notion_database_list.py` to discover new databases
2. Review and edit `notion_database_list.json` to set replication flags
3. Use `notion_database_structure.py` to analyze new database schemas
4. Run `setup_notion_relations_system.py` (or the SQL directly) to (re)detect relationships
5. Execute `notion_supabase_sync.py` to sync data
6. Use `notion_unify_data.py` to consolidate related data

## 📄 License

This project is part of the automation suite for personal/business use.

## 🆘 Support

For issues or questions, please check the logs first and ensure all configuration files are properly set up. The comprehensive logging system provides detailed information for troubleshooting.
