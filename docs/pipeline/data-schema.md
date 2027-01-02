# Data schema

The Supabase (PostgreSQL) schema behind the reporting pipeline: raw per-platform
tables, the consolidated daily aggregates, and the Notion sync tables. It is a
reference file separate from `README.md`'s orientation map — the README links
here rather than carrying the column-level detail.

## Database architecture

The system uses PostgreSQL (via Supabase) with a normalized schema that separates raw data collection from aggregated analytics. The two consolidated `profile` / `posts` tables use `date` as the sole primary key; the raw per-platform tables and the Notion-synced tables use their own composite keys — see each table's fields below.

## Raw data tables

The system creates individual tables for each platform and data type to store raw API responses:

### Profile tables
- **`linkedin_profile`**: LinkedIn follower counts and profile data
- **`instagram_profile`**: Instagram follower counts and profile data
- **`twitter_profile`**: Twitter/X follower counts and profile data
- **`threads_profile`**: Threads follower counts and profile data
- **`substack_profile`**: Substack subscriber counts and profile data

**Common profile fields** (composite `PRIMARY KEY (date, platform, data_type)`):
- `date` (date): Date of data collection
- `platform` (text): Platform identifier
- `data_type` (text): Data type identifier ('profile')
- `num_followers` (integer): Number of followers/subscribers

### Posts tables
- **`linkedin_posts`**: LinkedIn post performance metrics
- **`instagram_posts`**: Instagram post performance metrics
- **`twitter_posts`**: Twitter/X post performance metrics
- **`threads_posts`**: Threads post performance metrics
- **`substack_posts`**: Substack post performance metrics

**Common posts fields** (composite `PRIMARY KEY (date, platform, data_type, post_id)`):
- `date` (date): Date of data collection
- `platform` (text): Platform identifier
- `data_type` (text): Data type identifier ('posts')
- `post_id` (text): Unique post identifier
- `posted_at` (date): Date when post was published
- `is_video` (integer): Boolean flag (1 for video, 0 for non-video)
- `num_likes` (integer): Number of likes/reactions
- `num_comments` (integer): Number of comments
- `num_reshares` (integer): Number of reshares/reposts

## Aggregated tables

### Profile summary table
**`profile`** - Consolidated daily follower counts across all platforms:
- `date` (date, PRIMARY KEY): Date of data collection
- `num_followers_linkedin` (integer): LinkedIn follower count
- `num_followers_instagram` (integer): Instagram follower count
- `num_followers_twitter` (integer): Twitter follower count
- `num_followers_substack` (integer): Substack subscriber count
- `num_followers_threads` (integer): Threads follower count

### Posts summary table
**`posts`** - Daily post performance metrics separated by content type:
- `date` (date, PRIMARY KEY): Date of data collection

**Non-video posts (by platform):**
- `post_id_*_no_video`: Post ID for latest non-video content
- `posted_at_*_no_video`: Publication date
- `num_likes_*_no_video`: Engagement metrics
- `num_comments_*_no_video`: Comment counts
- `num_reshares_*_no_video`: Share counts

**Video posts (by platform):**
- `post_id_*_video`: Post ID for latest video content
- `posted_at_*_video`: Publication date
- `num_likes_*_video`: Engagement metrics
- `num_comments_*_video`: Comment counts
- `num_reshares_*_video`: Share counts

*(* = linkedin, instagram, twitter, substack, threads)

## Two stages

- **Raw:** the platform tables above store each source's own answer.
- **Consolidated:** SQL scripts merge them into the daily `profile` / `posts` tables, joined by `date`.

## `notion_*` tables

Nothing fills or reads the `notion_*` content tables: they are an old copy of the content databases, left in place. `notion_tracking` is the exception: `notion_update` logs each field it changes there.
