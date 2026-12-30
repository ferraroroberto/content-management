"""Newsletter pipeline orchestrator.

The weekly newsletter workflow, split into independent, non-interactive steps
so each can run on its own and stream cleanly to the Streamlit app. The same
subcommands back both the app and ``launch_newsletter.bat`` — there is no
Streamlit-only path.

Subcommands::

    python -m tools.newsletter.newsletter_pipeline bootstrap                         # ensure Chrome on :9222 (targeted)
    python -m tools.newsletter.newsletter_pipeline schedule  [--count N] [--target 8] [--dry-run] [--debug]
    python -m tools.newsletter.newsletter_pipeline archive   [--debug]               # open tabs -> Notion
    python -m tools.newsletter.newsletter_pipeline normalize [--days 14] [--debug]   # titles + URLs
    python -m tools.newsletter.newsletter_pipeline build     --newsletter NNN [--debug] [--no-open]
                                     [--must-read 1|2|3 | --no-must-read]
    python -m tools.newsletter.newsletter_pipeline create    --newsletter NNN [--days 14] [--debug]
    python -m tools.newsletter.newsletter_pipeline all       [--newsletter NNN] [--days 14] [--debug]
    python -m tools.newsletter.newsletter_pipeline substack-draft --newsletter NNN [--title T] [--subtitle S]
                                     [--must-read 1|2|3] [--delete-after] [--no-open] [--debug]

* ``bootstrap`` launches the dedicated newsletter Chrome on :9222 **without**
  killing the everyday browser (see ``tools/newsletter/bootstrap_chrome.py``).
* ``schedule`` tops the buffer of future newsletter rows in Notion back up to
  8, so ``archive`` always has a row to file articles against (see
  ``tools/newsletter/schedule_editions.py``). Not part of ``create`` / ``all``.
* ``archive`` / ``normalize`` / ``build`` / ``create`` are all non-interactive.
* ``create`` = archive -> normalize -> build (no must-read prompt), chained.
* ``all`` is the one sanctioned interactive console flow: bootstrap -> a single
  "open your tabs, press Enter" pause (you can't archive tabs that aren't open
  yet) -> archive -> normalize -> build with the interactive must-read prompt.
* No subcommand defaults to ``all`` so existing muscle memory keeps working.
* ``substack-draft`` pushes the built lists into a private Substack draft over
  the native HTTP API. Deliberately **not** part of ``create`` / ``all``: it
  writes to an external platform, so it stays an explicit, re-runnable step.

Mirrors the shape of ``tools/reporting/reporting_pipeline.py`` / ``tools/planning/planning_pipeline.py``.
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# Force UTF-8 stdio so emoji log lines don't crash Windows' cp1252 console.
from common.console import force_utf8_stdio  # noqa: E402
from common.logger_config import configure_root_logging  # noqa: E402

force_utf8_stdio()

from tools.newsletter import (  # noqa: E402
    bootstrap_chrome,  # noqa: E402
    build_newsletter,
    normalize_names,
    normalize_url,
    schedule_editions,  # noqa: E402
    substack_draft,  # noqa: E402
)
from tools.newsletter import pipeline as archive_pipeline  # noqa: E402
from tools.newsletter._normalizer_base import UpdateFailedError  # noqa: E402

logger = logging.getLogger("newsletter_pipeline")


# ----------------------------------------------------------------- step helpers


def _wait_for_user(prompt: str) -> None:
    print()
    try:
        input(prompt)
    except (EOFError, KeyboardInterrupt):
        logger.error("❌ Cancelled by user.")
        raise SystemExit(2)


def _banner(title: str) -> None:
    logger.info("\n%s\n>>> %s\n%s", "=" * 60, title, "=" * 60)


# ---------------------------------------------------------------------- steps


def step_bootstrap() -> int:
    _banner("bootstrap Chrome on :9222 (targeted — everyday browser untouched)")
    return bootstrap_chrome.ensure_chrome()


def step_schedule(*, count: int | None, target: int, dry_run: bool,
                  debug: bool) -> int:
    _banner("schedule future newsletter editions in Notion")
    return schedule_editions.run(count=count, target=target,
                                 dry_run=dry_run, debug=debug)


def step_archive(debug: bool) -> int:
    _banner("archive open Chrome tabs to Notion")
    if not bootstrap_chrome.debug_port_up():
        logger.error(
            "❌ Chrome isn't responding on its debug port — run the bootstrap step first\n"
            "   (the '① Bootstrap Chrome' button, or:\n"
            "       python -m tools.newsletter.newsletter_pipeline bootstrap )"
        )
        return 1
    return archive_pipeline.run_batch(write=True, debug=debug)


def step_normalize(days: int, debug: bool) -> int:
    rc = 0
    for name, run_step in (
        ("normalize_names", lambda: normalize_names.run(days=days, dry_run=False, debug=debug)),
        ("normalize_url", lambda: normalize_url.run(days=days, dry_run=False, testing_mode=False, debug=debug)),
    ):
        _banner(f"{name} (last {days} days)")
        try:
            run_step()
        except UpdateFailedError as err:
            logger.error("❌ %s: %s", name, err)
            rc = 1
    return rc


def step_build(newsletter_number: str | None, debug: bool, *,
               interactive_must_read: bool, open_browser: bool,
               must_read: int | None) -> int:
    _banner("build newsletter HTML")
    if not newsletter_number:
        if interactive_must_read:
            try:
                newsletter_number = input("Enter newsletter number (e.g. 057): ").strip()
            except (EOFError, KeyboardInterrupt):
                raise SystemExit(2)
        if not newsletter_number:
            logger.error("❌ newsletter number is required (--newsletter NNN)")
            return 1
    out_path = build_newsletter.run(
        newsletter_number, debug=debug,
        interactive_must_read=interactive_must_read,
        open_browser=open_browser, must_read=must_read,
    )
    logger.info("🎉 Newsletter HTML: %s", out_path)
    return 0


def step_substack_draft(newsletter_number: str, debug: bool, *,
                        title: str | None, subtitle: str,
                        must_read: int | None, delete_after: bool,
                        open_browser: bool) -> int:
    _banner("create Substack draft edition (private — nothing is sent)")
    try:
        substack_draft.run(
            newsletter_number, title=title, subtitle=subtitle,
            must_read=must_read, delete_after=delete_after,
            open_browser=open_browser, debug=debug,
        )
    except substack_draft.SessionExpiredError as err:
        logger.error("❌ %s", err)
        return 2
    return 0


# --------------------------------------------------------------- composite flows


def run_create(*, days: int, newsletter_number: str | None, debug: bool) -> int:
    """archive -> normalize -> build (no must-read prompt). Non-interactive."""
    if not newsletter_number:
        logger.error("❌ newsletter number is required for 'create' (--newsletter NNN)")
        return 1
    rc = step_archive(debug=debug)
    if rc != 0:
        return rc
    rc = step_normalize(days=days, debug=debug)
    if rc != 0:
        return rc
    return step_build(
        newsletter_number, debug=debug,
        interactive_must_read=False, open_browser=True, must_read=None,
    )


def run_all(*, days: int, newsletter_number: str | None, debug: bool) -> int:
    """Full interactive console sequence with a single manual pause."""
    rc = step_bootstrap()
    if rc != 0:
        return rc
    _wait_for_user(
        ">>> Open every newsletter article tab in the Chrome window, then press Enter…"
    )
    rc = step_archive(debug=debug)
    if rc != 0:
        return rc
    _wait_for_user(">>> Press Enter when you're ready to normalise names + URLs…")
    rc = step_normalize(days=days, debug=debug)
    if rc != 0:
        return rc
    return step_build(
        newsletter_number, debug=debug,
        interactive_must_read=True, open_browser=True, must_read=None,
    )


# --------------------------------------------------------------------- CLI


def _add_days(p: argparse.ArgumentParser) -> None:
    p.add_argument("--days", type=int, default=14,
                   help="Look back N days for normalize (default 14)")


def _add_newsletter(p: argparse.ArgumentParser, *, required: bool) -> None:
    p.add_argument("--newsletter", type=str, default=None, required=required,
                   help="Newsletter number, e.g. 057 or N057")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Newsletter pipeline: schedule → bootstrap → archive → normalize → build."
    )
    parser.add_argument("--debug", action="store_true",
                        help="Verbose logs (also accepted per-subcommand)")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("bootstrap", help="Ensure Chrome is up on :9222 (targeted)")

    p_sched = sub.add_parser(
        "schedule", help="Create the missing future newsletter rows in Notion")
    p_sched.add_argument("--count", type=int, default=None,
                         help="Create exactly N editions (default: top the "
                              "buffer up to --target)")
    p_sched.add_argument("--target", type=int, default=schedule_editions.DEFAULT_TARGET,
                         help="Desired number of future editions "
                              f"(default {schedule_editions.DEFAULT_TARGET})")
    p_sched.add_argument("--dry-run", action="store_true",
                         help="Print the rows that would be created; write nothing")
    p_sched.add_argument("--debug", action="store_true")

    p_arch = sub.add_parser("archive", help="Archive open Chrome tabs to Notion")
    p_arch.add_argument("--debug", action="store_true")

    p_norm = sub.add_parser("normalize", help="Normalize article titles + URLs")
    _add_days(p_norm)
    p_norm.add_argument("--debug", action="store_true")

    p_build = sub.add_parser("build", help="Build the newsletter HTML")
    _add_newsletter(p_build, required=False)
    p_build.add_argument("--debug", action="store_true")
    p_build.add_argument("--no-open", action="store_true",
                         help="Don't open the rendered HTML in the browser")
    mr = p_build.add_mutually_exclusive_group()
    mr.add_argument("--must-read", type=int, choices=(1, 2, 3), default=None,
                    help="Compose + copy the must-read line non-interactively")
    mr.add_argument("--no-must-read", action="store_true",
                    help="Skip the must-read step entirely (app's non-blocking path)")

    p_create = sub.add_parser("create", help="archive → normalize → build (non-interactive)")
    _add_newsletter(p_create, required=True)
    _add_days(p_create)
    p_create.add_argument("--debug", action="store_true")

    p_sbd = sub.add_parser("substack-draft",
                           help="Create a private Substack draft edition from the newsletter")
    _add_newsletter(p_sbd, required=True)
    p_sbd.add_argument("--title", default=None,
                       help="Draft title (defaults to the must-read line when "
                            "--must-read is given, else the newsletter number)")
    p_sbd.add_argument("--subtitle", default="")
    p_sbd.add_argument("--must-read", type=int, choices=(1, 2, 3), default=None,
                       help="Feature this permutation's leading article as the "
                            "draft title and the 'one must read' section")
    p_sbd.add_argument("--delete-after", action="store_true",
                       help="Delete the draft after creating it (smoke test)")
    p_sbd.add_argument("--no-open", action="store_true",
                       help="Don't open the created draft in the browser")
    p_sbd.add_argument("--debug", action="store_true")

    p_all = sub.add_parser("all", help="Full interactive console sequence")
    _add_newsletter(p_all, required=False)
    _add_days(p_all)
    p_all.add_argument("--debug", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    debug = bool(getattr(args, "debug", False))
    configure_root_logging(debug)
    cmd = args.cmd or "all"

    if cmd == "bootstrap":
        return step_bootstrap()
    if cmd == "schedule":
        return step_schedule(count=args.count, target=args.target,
                             dry_run=args.dry_run, debug=debug)
    if cmd == "archive":
        return step_archive(debug=debug)
    if cmd == "normalize":
        return step_normalize(days=args.days, debug=debug)
    if cmd == "build":
        # build default (no must-read flags) → interactive prompt.
        interactive = args.must_read is None and not args.no_must_read
        return step_build(
            args.newsletter, debug=debug,
            interactive_must_read=interactive,
            open_browser=not args.no_open,
            must_read=args.must_read,
        )
    if cmd == "substack-draft":
        return step_substack_draft(
            args.newsletter, debug=debug,
            title=args.title, subtitle=args.subtitle,
            must_read=args.must_read, delete_after=args.delete_after,
            open_browser=not args.no_open,
        )
    if cmd == "create":
        return run_create(days=args.days, newsletter_number=args.newsletter, debug=debug)
    # "all" (explicit or default)
    return run_all(
        days=getattr(args, "days", 14),
        newsletter_number=getattr(args, "newsletter", None),
        debug=debug,
    )


if __name__ == "__main__":
    raise SystemExit(main())
