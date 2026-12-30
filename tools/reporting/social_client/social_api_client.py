import argparse
import importlib
import json
import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import requests

# Add the parent directory to sys.path to allow importing from sibling packages
sys.path.append(str(Path(__file__).parents[3]))
from common.runtime_files import ensure_folder, open_for_write
from config.loader import load_full_config as load_config
from config.logger_config import setup_logger
from src.pooled_http import pooled_request
from tools.reporting.results_paths import results_folder

if sys.platform == "win32":
    import msvcrt

# Set up logger. Module-scope default is a real (unconfigured) Logger — never
# None — so `logger.xxx(...)` calls elsewhere in this module are plain Logger
# calls with no Optional to work around. `configure_logger()` replaces it
# with the fully-configured (handlers + formatter) instance.
logger = logging.getLogger("social_api_client")

def interruptible_sleep(seconds: int) -> bool:
    """Sleep up to `seconds`, returning True immediately if user presses 'x'."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if sys.platform == "win32" and msvcrt.kbhit() and msvcrt.getwch().lower() == 'x':
            return True
        time.sleep(0.1)
    return False

def configure_logger(debug_mode: bool = False) -> logging.Logger:
    """Set up logger with appropriate level based on debug mode."""
    global logger
    log_level = logging.DEBUG if debug_mode else logging.INFO
    logger = setup_logger("social_api_client", file_logging=False, level=log_level)
    return logger

def check_file_exists_for_date(platform_key: str, config: dict[str, Any], date_str: str) -> tuple[bool, str]:
    """Check if a file already exists for the specified date for this platform."""
    # Determine platform and data type from platform_key
    parts = platform_key.split('_')
    platform = parts[0]
    data_type = parts[1] if len(parts) > 1 else "data"
    
    # Get results directory from config or use default
    results_dir_relative = config.get("folder_results_raw", "results/raw")
    
    results_dir = str(results_folder(results_dir_relative))
    
    # Generate filename with provided date
    filename = f"{platform}_{data_type}_{date_str}.json"
    file_path = os.path.join(results_dir, filename)
    
    # Check if file exists
    exists = os.path.exists(file_path)
    if exists:
        logger.info(f"🔄 Found existing file for {platform_key} dated {date_str}: {filename}")
    return exists, file_path

def _fetch_via_module(module_suffix, label, platform_key, reference_date):
    """Delegate to a per-platform fetcher module in ``tools.reporting.scrape_client``.

    ``platform_key`` is e.g. ``"linkedin_profile"`` → module
    ``tools.reporting.scrape_client.linkedin{module_suffix}``, function
    ``fetch_profile(reference_date)``. Shared implementation for
    ``_fetch_via_playwright`` (``module_suffix=""``) and ``_fetch_via_native``
    (``module_suffix="_native"``) — the two previously differed only in that
    suffix and a log emoji.
    """
    parts = platform_key.split('_', 1)
    if len(parts) != 2:
        logger.error(f"❌ Cannot dispatch {platform_key!r} — expected '<platform>_<data_type>'")
        return None
    platform, data_type = parts
    fn_name = f"fetch_{data_type}"
    module_name = f"tools.reporting.scrape_client.{platform}{module_suffix}"
    try:
        # security-exempt: the package is constant and the platform comes from the config keys the caller iterates
        module = importlib.import_module(module_name)
    except ImportError as err:
        logger.error(f"❌ No {label} module for {platform!r}: {err}")
        return None
    fn = getattr(module, fn_name, None)
    if fn is None:
        logger.error(f"❌ {label} fetcher {platform!r} has no {fn_name}()")
        return None
    logger.info(f"🌐 Fetching {platform_key} via {label}")
    try:
        return fn(reference_date)
    except Exception as err:
        logger.error(f"❌ {label} fetch of {platform_key} failed: {err}", exc_info=True)
        return None


def _fetch_via_playwright(platform_key, reference_date):
    """Delegate to the per-platform Playwright scraper in ``reporting.scrape_client``."""
    return _fetch_via_module("", "Playwright", platform_key, reference_date)


def _fetch_via_native(platform_key, reference_date):
    """Delegate to the per-platform native-API fetcher in ``reporting.scrape_client``.

    The native fetchers hit the platform's own HTTP API directly (cookie auth);
    they return the same envelope as the Playwright scrapers, so they are drop-in
    interchangeable via the ``source`` config flag.
    """
    return _fetch_via_module("_native", "native API", platform_key, reference_date)


# Retries for the playwright/native scrape sources, run between attempts. A
# transient timing hiccup (cold browser profile, slow page load on the 06:00
# scheduled run) shouldn't permanently drop a day's data — mirrors the
# resilience the RapidAPI branch below already has, just with a shorter
# backoff since each attempt re-launches a full browser session.
SCRAPE_RETRY_BACKOFF = [20, 60]  # seconds between attempts

# Per-request cap for the RapidAPI branch: without it a host that accepts the
# connection and then stalls never raises, so the retry ladder below never
# fires and the unattended daily run hangs forever.
RAPIDAPI_TIMEOUT_S = 60


def _fetch_scrape_with_retries(fetch_fn, platform_key, reference_date):
    """Retry a Playwright/native scrape fetch on failure before giving up."""
    attempts = len(SCRAPE_RETRY_BACKOFF) + 1
    for attempt in range(attempts):
        data = fetch_fn(platform_key, reference_date)
        if data:
            return data
        if attempt < attempts - 1:
            wait_time = SCRAPE_RETRY_BACKOFF[attempt]
            logger.info(f"⏳ Retrying {platform_key} in {wait_time} seconds (attempt {attempt+2}/{attempts})...")
            if interruptible_sleep(wait_time):
                logger.info(f"⏩ {platform_key} skipped by user")
                return None
    logger.error(f"❌ All {attempts} attempts failed for {platform_key}")
    return None


def get_api_data(platform_key: str, config: Optional[dict[str, Any]], reference_date: Optional[str] = None) -> Optional[Any]:
    """Fetch data for the specified platform with retries and exponential backoff.

    Dispatches on ``api_config['source']``:

    * ``"playwright"`` → delegates to ``reporting.scrape_client.<platform>.fetch_<data_type>``
      which drives the platform's persistent Chrome profile via the existing
      ``tools/planning/<platform>/<platform>_session.py`` session class (stealth
      launch comes from ``config/chrome_launch.py``). Retried per
      ``SCRAPE_RETRY_BACKOFF``.
    * ``"native"`` → delegates to ``reporting.scrape_client.<platform>_native.fetch_<data_type>``
      which calls the platform's own HTTP API directly with cookie auth (no
      browser). Used by Substack's follower count. Retried per
      ``SCRAPE_RETRY_BACKOFF``.
    * anything else (including the default when the key is absent) → RapidAPI
      HTTP call as before.
    """
    if not config or platform_key not in config:
        logger.error(f"❌ {platform_key} configuration not found in config file")
        return None

    api_config = config[platform_key]

    source = api_config.get('source', 'rapidapi')
    if source == 'playwright':
        return _fetch_scrape_with_retries(_fetch_via_playwright, platform_key, reference_date)
    if source == 'native':
        return _fetch_scrape_with_retries(_fetch_via_native, platform_key, reference_date)
    if source != 'rapidapi':
        logger.error(f"❌ Unknown source '{source}' for {platform_key} — expected 'rapidapi', 'playwright', or 'native'")
        return None

    logger.info(f"🔍 Fetching {platform_key} data")

    url = api_config.get('api_url')
    headers = {
        "x-rapidapi-key": api_config.get('api_key'),
        "x-rapidapi-host": api_config.get('api_host')
    }
    querystring = api_config.get('querystring', {})

    retries = 5
    backoff_times = [30, 60, 120, 240, 480]  # seconds

    for attempt in range(retries):
        try:
            logger.debug(f"📡 Making API request to {url} (attempt {attempt+1}/{retries})")
            logger.debug(f"🔑 Using query parameters: {querystring}")
            # security-exempt: api_url is the owner's own config.json entry naming a RapidAPI host, which the
            # API key is bound to; no mail, page or request supplies it
            response = pooled_request("GET", url, headers=headers, params=querystring, timeout=RAPIDAPI_TIMEOUT_S)
            response.raise_for_status()  # Raise an exception for bad status codes
            data = response.json()
            logger.info(f"✅ Successfully retrieved {platform_key} data")
            return data
        except requests.exceptions.RequestException as e:
            preview = getattr(e.response, 'content', b'')[:200] if hasattr(e, 'response') else b''
            logger.error(f"❌ Error fetching {platform_key} data (attempt {attempt+1}/{retries}): {e}{f' | response: {preview}' if preview else ''}")
            # Only backoff if not the last attempt
            if attempt < retries - 1:
                wait_time = backoff_times[attempt]
                if attempt == 0:
                    logger.info("💡 Press 'x' during the wait to skip this endpoint")
                logger.info(f"⏳ Retrying in {wait_time} seconds...")
                if interruptible_sleep(wait_time):
                    logger.info(f"⏩ {platform_key} skipped by user")
                    return None
            else:
                logger.error(f"❌ All {retries} attempts failed for {platform_key}")
                return None

def save_results(platform_key: str, data: Any, config: dict[str, Any], date_str: str) -> Optional[str]:
    """Save the results to a JSON file in the results directory."""
    if not data:
        logger.warning(f"⚠️ No data to save for {platform_key}")
        return
    
    logger.info(f"💾 Saving {platform_key} data")

    # Determine platform and data type from platform_key
    parts = platform_key.split('_')
    platform = parts[0]
    data_type = parts[1] if len(parts) > 1 else "data"
    
    # Get results directory from config or use default
    results_dir_relative = config.get("folder_results_raw", "results/raw")
    
    results_dir = str(results_folder(results_dir_relative))
    
    ensure_folder(results_dir)
    
    # Add metadata
    result_data = {
        "date": date_str,
        "platform": platform,
        "data_type": data_type,
        "data": data
    }
    
    # Generate filename with date
    filename = f"{platform}_{data_type}_{date_str}.json"
    file_path = os.path.join(results_dir, filename)
    
    # Check if file already exists and delete it
    if os.path.exists(file_path):
        os.remove(file_path)
        logger.info(f"🗑️  Deleted existing file: {file_path}")
    
    # Save to file
    with open_for_write(file_path, 'w', encoding='utf-8') as file:
        json.dump(result_data, file, indent=4, ensure_ascii=False)
    
    logger.info(f"✅ Results saved to {file_path}")
    return file_path

def process_all_endpoints(
    config: Optional[dict[str, Any]],
    debug_mode: bool = False,
    specific_platform: Optional[str] = None,
    skip_existing: bool = True,
    reference_date: Optional[str] = None,
) -> None:
    """Process all API endpoints defined in the config file or a specific one if provided."""
    if not config:
        logger.error("❌ Failed to load configuration")
        return
    
    if not reference_date:
        reference_date = datetime.now().strftime('%Y-%m-%d')
    
    # Filter out configuration parameters that aren't API endpoints
    config_endpoints = {k: v for k, v in config.items() if isinstance(v, dict) and 'api_url' in v}
    
    # Filter for specific platform if provided
    if specific_platform:
        if specific_platform in config_endpoints:
            config_endpoints = {specific_platform: config_endpoints[specific_platform]}
            logger.info(f"🎯 Processing only '{specific_platform}' endpoint")
        else:
            logger.error(f"❌ Specified platform '{specific_platform}' not found in configuration")
            logger.info(f"📋 Available platforms: {', '.join(config_endpoints.keys())}")
            return
    
    # Count total number of endpoints
    total_endpoints = len(config_endpoints.keys())
    logger.info(f"🔢 Found {total_endpoints} endpoints to process")
    
    # Process each endpoint
    completed = 0
    skipped = 0
    
    for platform_key in config_endpoints.keys():
        logger.info(f"🚀 Processing {platform_key} ({completed+1+skipped}/{total_endpoints})")
        
        # Check if file already exists for today
        if skip_existing:
            file_exists, file_path = check_file_exists_for_date(platform_key, config, reference_date)
            if file_exists:
                logger.info(f"⏩ Skipping {platform_key} - data already collected for {reference_date}")
                skipped += 1
                logger.info(f"📊 Progress: {completed+skipped}/{total_endpoints} processed ({(completed+skipped)/total_endpoints*100:.1f}%) [{skipped} skipped]")
                continue
        
        # Get data
        data = get_api_data(platform_key, config, reference_date=reference_date)
        if data:
            # Save results
            file_path = save_results(platform_key, data, config, reference_date)
            logger.info(f"✅ {platform_key} data saved to {file_path}")
        else:
            logger.error(f"❌ Failed to retrieve {platform_key} data")
        
        completed += 1
        logger.info(f"📊 Progress: {completed+skipped}/{total_endpoints} processed ({(completed+skipped)/total_endpoints*100:.1f}%) [{skipped} skipped]")
        
        # If in debug mode and not the last endpoint, ask user if they want to continue
        if debug_mode and (completed + skipped) < total_endpoints:
            proceed = input(f"\nContinue to next endpoint? (y/n): ").lower()
            if proceed != 'y':
                logger.info("⏹️  Processing stopped by user")
                break
            # Add a small delay to prevent rate limiting
            time.sleep(1)
    
    logger.info(f"✅ Completed processing {completed+skipped}/{total_endpoints} endpoints")
    if skipped > 0:
        logger.info(f"🔄 {skipped} endpoints were skipped - data already collected for {reference_date}")
    logger.info(f"📈 {completed} new data collections performed")

def parse_arguments() -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(description='Social API Client to fetch data from various platforms.')
    
    # Add arguments for all interactive prompts
    parser.add_argument('--debug', action='store_true', help='Enable debug mode')
    parser.add_argument('--skip-existing', action='store_true', default=True, 
                        help='Skip platforms with today\'s data already collected')
    parser.add_argument('--no-skip', action='store_false', dest='skip_existing',
                        help='Do not skip platforms with today\'s data already collected')
    parser.add_argument('--platform', type=str, default=None,
                        help='Process specific platform (leave empty for all platforms)')
    
    parser.add_argument('--date', type=str, help='Reference date in YYYY-MM-DD format')
    
    return parser.parse_args()

def main(args: Optional[argparse.Namespace] = None) -> None:
    """Main function to execute the social API client."""
    if args is None:
        # Use command-line arguments if available, otherwise parse them
        args = parse_arguments()
    
    # Configure logger with appropriate level based on args
    debug_mode = args.debug
    configure_logger(debug_mode)
    
    # Set reference date
    reference_date = args.date
    if not reference_date:
        reference_date = datetime.now().strftime('%Y-%m-%d')
    
    logger.info("🚀 Starting Social API Client")
    logger.info(f"🐞 Debug mode: {'Enabled' if debug_mode else 'Disabled'}")
    logger.info(f"📅 Reference date: {reference_date}")
    
    # Load configuration
    config = load_config()

    # Use arguments instead of prompts
    skip_existing = args.skip_existing
    logger.info(f"⏩ Skip existing: {'Enabled' if skip_existing else 'Disabled'}")
    
    specific_platform = args.platform
    if specific_platform:
        logger.info(f"🎯 Targeting specific platform: {specific_platform}")
    
    # Process endpoints
    process_all_endpoints(config, debug_mode, specific_platform, skip_existing, reference_date)
    
    logger.info("✅ Social API Client completed")

if __name__ == "__main__":
    main()
