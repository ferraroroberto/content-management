# Configuration Directory

This directory contains all configuration files for the social media content management automation system.

## Files Overview

### 1. `config.json`
Main configuration file containing API credentials and settings for various social media platforms and services.

**Structure:**
- **General Settings**
  - `folder_results_raw`: Directory for raw API responses
  - `folder_results_processed`: Directory for processed data

- **Supabase Configuration**
  - Database connection settings
  - Table names for posts and profile data
  - Upload enablement flag

- **Social Media Platform Configurations**
  Each platform (LinkedIn, Instagram, Twitter, Threads, Substack) has two sections:
  - `{platform}_profile`: Profile data API configuration
  - `{platform}_posts`: Posts data API configuration
  
  Each section contains:
  - `api_url`: API endpoint URL
  - `api_key`: RapidAPI key
  - `api_host`: API host header
  - `querystring`: Query parameters (username, user ID, etc.)

- **Notion Integration**
  - API token
  - Database configurations
  - Field mappings for updating Notion with social media metrics

### 2. `config_example.json`
Template configuration file with placeholder values. Copy this file to `config.json` and fill in your settings. Its secrets are `${VAR}` references, listed in the repo root's `.env.example`.

### 3. `mapping.json`
Defines data extraction and transformation rules for each social media platform.

**Structure:**
- Each platform has profile and posts mapping configurations
- Field mappings include:
  - `path`: JSON path to extract data from API response
  - `type`: Data type (integer, string, boolean_exists, custom)
  - `required`: Whether the field is mandatory
  - `transform`: Optional transformation logic (for custom types)

**Supported Platforms:**
- LinkedIn (profile & posts)
- Instagram (profile & posts)
- Twitter (profile & posts)
- Threads (profile & posts)
- Substack (profile & posts)

The Python that reads these files is in [`common/`](../common/README.md).

## Usage

1. Copy `config_example.json` to `config.json`
2. Fill in your settings, and put API credentials in the repo-root `.env` (copy `.env.example` to it)
3. Adjust `mapping.json` if API response structures change
## Security Notes

- Secrets belong in `.env`; `config.json` refers to them as `${VAR}`. A literal value in `config.json` still works
- **Never commit `config.json` or `.env` to version control**
- Keep `config_example.json` updated with structure changes

## Field Mappings

The system extracts the following metrics from each platform:

### Profile Metrics
- `num_followers`: Total follower count

### Post Metrics
- `post_id`: Unique identifier for the post
- `posted_at`: Timestamp when posted
- `is_video`: Boolean indicating if post contains video
- `num_likes`: Total likes/reactions
- `num_comments`: Total comments
- `num_reshares`: Total shares/reposts (where applicable)

## Notion Integration

The configuration supports updating Notion databases with social media metrics:

- **Follower Fields**: Updates follower counts for each platform
- **Post Fields**: Updates engagement metrics for individual posts
- **Video Post Tracking**: Separate fields for video content on supported platforms
