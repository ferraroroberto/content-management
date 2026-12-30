"""Check-IP tab — triage where my illustrations are being reused.

Reverse-image search results land in a SQLite store (``tools/check_ip/``); this tab
is where they get judged. Filter down to a slice, read what the screening skill
proposed, set the verdict and the follow-up trail, click Apply.

UI only: every read and write goes through ``tools.check_ip.review`` / ``.screen``.
Nothing is saved until Apply — the data editor's edits sit in session state
until then, the same contract as the triage tab.

The search run is a subprocess in the shared ``"check-ip"`` process slot, so
the status badge, live log panel and sidebar behave like the other pipelines.
It spends real money (one SerpAPI call per image), so the live run sits behind
an explicit toggle and defaults to a dry run.
"""

from __future__ import annotations

from contextlib import closing

import pandas as pd
import streamlit as st

from tools.app.process_runner import (
    VENV_PY,
    is_running,
    render_log_panel,
    render_status_badge,
    start_pipeline,
)
from tools.check_ip import db, review, screen

PIPELINE_NAME = "check-ip"


# ---------------------------------------------------------------------------
# cached reads — the store is local and fast, but the table redraws on every
# widget interaction, so a short TTL still saves a lot of pointless queries.


@st.cache_data(ttl=5, show_spinner=False)
def _overview() -> dict:
    with closing(db.connect()) as conn:
        return review.overview(conn)


@st.cache_data(ttl=5, show_spinner=False)
def _breakdown() -> pd.DataFrame:
    with closing(db.connect()) as conn:
        return review.source_breakdown(conn)


@st.cache_data(ttl=5, show_spinner=False)
def _images(source: str | None) -> list[dict]:
    with closing(db.connect()) as conn:
        return review.images(conn, source=source)


@st.cache_data(ttl=5, show_spinner=False)
def _frame(source: str | None, image: str | None, status: str, canonical: bool, limit: int,
           sort: str) -> pd.DataFrame:
    with closing(db.connect()) as conn:
        return review.results_frame(conn, source=source, image=image, status=status,
                                    canonical_only=canonical, limit=limit, sort=sort)


@st.cache_data(ttl=5, show_spinner=False)
def _queue_stats(source: str | None) -> dict:
    with closing(db.connect()) as conn:
        return screen.stats(conn, source=source)


def _invalidate() -> None:
    for fn in (_overview, _breakdown, _images, _frame, _queue_stats):
        fn.clear()


# ---------------------------------------------------------------------------
# callbacks — on_click, never `if st.button(...)`


def _apply(editor_key: str) -> None:
    base: pd.DataFrame = st.session_state[f"{editor_key}-base"]
    edits = (st.session_state.get(editor_key) or {}).get("edited_rows", {})
    rows = base.to_dict("records")
    for idx, patch in edits.items():
        rows[int(idx)].update(patch)
    try:
        with closing(db.connect()) as conn:
            st.session_state["check-ip-last-apply"] = review.apply_decisions(conn, rows)
    except Exception as err:  # noqa: BLE001 — surfaced as st.error below
        st.session_state["check-ip-last-apply"] = {"error": str(err)}
    _invalidate()


def _launch(cmd: list[str]) -> None:
    _invalidate()
    start_pipeline(PIPELINE_NAME, cmd)


# ---------------------------------------------------------------------------
# sections


def _render_header() -> None:
    ov = _overview()
    cols = st.columns(9)
    cols[0].metric("illustrations", f"{ov['images']:,}")
    cols[1].metric("links found", f"{ov['results']:,}")
    cols[2].metric("canonical", f"{ov['canonical']:,}",
                   help="Unique findings still worth judging — a page found under several "
                        "images, or through several of its URLs, is folded to one row, and "
                        "retired rows are excluded.")
    cols[3].metric("retired", f"{ov['retired']:,}",
                   help=f"Kept, never shown: {db.RETIRED_REASON}. Nothing was deleted.")
    cols[4].metric("decided", f"{ov['decided']:,}")
    cols[5].metric("infringements", f"{ov['infringements']:,}",
                   help="Rows you marked ok = 0.")
    cols[6].metric("screened", f"{ov['screened']:,}",
                   help="Rows the check-ip skill has proposed a verdict for.")
    cols[7].metric("not fully assessed", f"{ov['not_fully_assessed']:,}",
                   help="Screened, but at least one of the three licence conditions was "
                        "never looked at. These are unchecked, not compliant — pick "
                        "\"not fully assessed\" below to re-screen them.")
    # The two unresolved states are shown side by side because they call for
    # different things: the one on the left needs another
    # screening pass, this one has had its pass and needs my eye instead.
    cols[8].metric("could not establish", f"{ov['indeterminate']:,}",
                   help="All three conditions were looked at and at least one could not be "
                        "established from the post — usually non-commercial use. Not "
                        "compliant and not re-screenable: pick \"could not be established\" "
                        "below to judge them myself.")
    if ov["not_fully_assessed"]:
        st.warning(
            f"⚠️ {ov['not_fully_assessed']:,} of {ov['screened']:,} screened rows are "
            "**not fully assessed** — an earlier pass only asked whether the post credited "
            "me, so non-commercial use and no-derivatives were never checked on them. "
            "They are counted as unknown, never as compliant."
            + (f" Not counted there: {ov['nothing_to_assess']:,} that can never be assessed "
               "at all — the post is gone, or carries no illustration of mine."
               if ov["nothing_to_assess"] else "")
        )
    if ov["indeterminate"]:
        st.info(
            f"🔍 {ov['indeterminate']:,} screened rows had **all three conditions looked at** "
            "and at least one could not be established from the post itself. Another "
            "screening pass would return the same answer, so they are mine to judge — they "
            "are not compliant, and they are not in the re-screen queue."
        )
    if ov.get("last_search"):
        st.caption(f"last reverse-image search: {ov['last_search']}")


def _render_run_controls() -> None:
    with st.expander("🔍 run a reverse-image search", expanded=False):
        st.caption(
            "One Google Lens search per illustration that is past its re-search window "
            "— **this costs money** (a SerpAPI call each, plus Imgur uploads for images "
            "not yet hosted). Dry run first; it reports what it *would* search and "
            "spends nothing."
        )
        running = is_running(PIPELINE_NAME)
        with st.container(horizontal=True, gap="small"):
            limit = st.number_input("limit images", min_value=0, max_value=5000, value=0, step=10,
                                    key="check-ip-limit",
                                    help="0 = every image that is due. Anything else caps the run.")
            live = st.toggle("live run (spends API credit)", value=False, key="check-ip-live")
            force = st.toggle("ignore re-search windows", value=False, key="check-ip-force",
                              help="Search every image even if it was searched recently.")

        cmd = [str(VENV_PY), "-m", "tools.check_ip.run"]
        if not live:
            cmd.append("--dry-run")
        if limit:
            cmd += ["--limit", str(int(limit))]
        if force:
            cmd.append("--force")

        # security-exempt: the panel binds to loopback only (.streamlit/config.toml); whoever presses this is at this PC.
        st.button(
            "▶ Run live search" if live else "▶ Dry run",
            key="check-ip-run",
            type="primary" if live else "secondary",
            disabled=running,
            on_click=_launch,
            args=(cmd,),
        )
        render_status_badge(PIPELINE_NAME)
        render_log_panel(PIPELINE_NAME)


def _render_breakdown() -> None:
    frame = _breakdown()
    if frame.empty:
        return
    with st.expander("📊 by platform", expanded=False):
        st.dataframe(frame, hide_index=True, width="stretch",
                     column_config={
                         "source": st.column_config.TextColumn("platform"),
                         "canonical": st.column_config.NumberColumn("canonical", format="%d"),
                         "pending": st.column_config.NumberColumn("undecided", format="%d"),
                         "infringements": st.column_config.NumberColumn("flagged", format="%d"),
                         "screened": st.column_config.NumberColumn("screened", format="%d"),
                     })


def _render_table() -> None:
    st.markdown("#### triage")
    with st.container(horizontal=True, gap="small"):
        source = st.selectbox("platform", list(review.SOURCES) + [review.OPEN_WEB, "any"],
                              index=0, key="check-ip-source")
        status = st.selectbox("show", list(review.STATUS_FILTERS), index=0, key="check-ip-status")
        sort = st.selectbox("order", list(review.SORT_ORDERS), index=0, key="check-ip-sort")
        limit = st.selectbox("rows", [100, 250, 500, 1000], index=1, key="check-ip-limit-rows")

    # None means "every platform"; review.OPEN_WEB means "no recognised
    # platform", which db.source_clause turns into a NULL test.
    source_arg = None if source == "any" else source

    image_options = ["(every illustration)"] + [r["filename"] for r in _images(source_arg)]
    image = st.selectbox("illustration", image_options, index=0, key="check-ip-image")
    image_arg = None if image == image_options[0] else image

    frame = _frame(source_arg, image_arg, status, True, int(limit), sort)
    if frame.empty:
        st.info("nothing matches these filters")
        return

    editor_key = f"check-ip-editor-{source}-{status}-{image}-{limit}"
    st.session_state[f"{editor_key}-base"] = frame

    qs = _queue_stats(source_arg)
    st.caption(_queue_caption(qs, sort))

    # Wrapped in a keyed container so the docs-capture mask can target this
    # grid alone (`.st-key-check-ip-grid`). Masking every [data-testid="stDataFrame"]
    # also hits the collapsed by-platform expander, which paints a phantom box
    # over the page — and that table is aggregate counts needing no mask.
    with st.container(key="check-ip-grid"):
        st.data_editor(
            frame,
            key=editor_key,
            hide_index=True,
            num_rows="fixed",
            width="stretch",
            height=min(900, 80 + 36 * len(frame)),
            column_order=["ok", "severity", "found_link", "local_image", "screen_verdict",
                          "assessed", "screen_credit_ok", "screen_noncommercial_ok",
                          "screen_unmodified_ok", "screen_outcome", "screen_reason",
                          "poster_url", "person", "chat", "report", "fixed", "title",
                          "post_date", "match_type", "source", "search_date"],
            disabled=["id", "local_image", "found_link", "title", "source", "match_type",
                      "post_date", "search_date", "duplicate", "screen_verdict",
                      "screen_reason", "poster_url", "screened_at", "severity", "assessed",
                      "screen_outcome", *db.CONDITION_COLUMNS],
            column_config=_grid_column_config(),
        )

    st.button("✅ Apply decisions", key=f"check-ip-apply-{editor_key}", type="primary",
              on_click=_apply, args=(editor_key,),
              help="Writes your verdict and follow-up trail for every edited row.")

    _render_last_apply()


def _queue_caption(qs: dict, sort: str) -> str:
    """The one-line queue summary above the triage grid."""
    return (
        f"{qs['pending']:,} undecided of {qs['canonical']:,} canonical on this platform · "
        f"{qs['screened']:,} screened · {qs['proposed_infringement']:,} proposed as infringement"
        + (f", {qs['severity_3']:,} of them worst-case" if qs["severity_3"] else "")
        + f" · {qs['not_fully_assessed']:,} screened but not fully assessed "
          f"(unknown, not compliant)"
        + (f" · {qs['indeterminate']:,} assessed but not establishable"
           if qs["indeterminate"] else "")
        + (f" · {qs['nothing_to_assess']:,} with nothing left to assess"
           if qs["nothing_to_assess"] else "")
        + f". Ordered {sort}. Nothing saves until you click Apply."
    )


def _grid_column_config() -> dict:
    """Column labels, widths and help for the triage grid."""
    return {
        "ok": st.column_config.SelectboxColumn(
            "verdict", options=[0, 1], width="small",
            help="0 = infringement, act on it · 1 = reviewed, acceptable use"),
        "found_link": st.column_config.LinkColumn("where it appears", display_text="open ↗",
                                                  width="small"),
        "local_image": st.column_config.TextColumn("illustration", width="medium"),
        "severity": st.column_config.NumberColumn(
            "⚠", width="small", format="%d",
            help="How many of the three licence conditions were found violated. "
                 "0 means none was — not that the post is compliant; check the "
                 "assessed column for that."),
        "assessed": st.column_config.CheckboxColumn(
            "all 3 checked", width="small",
            help="Ticked when credit, non-commercial and no-derivatives were all "
                 "looked at. Unticked means at least one was never assessed. "
                 "Ticked is not the same as compliant: a condition can be looked "
                 "at and still come back \"could not establish\", so read the "
                 "three condition columns for that."),
        "screen_credit_ok": st.column_config.TextColumn(
            "credit (BY)", width="small",
            help="Named, tagged, linked, or his own comment claims it. A bare "
                 # term-app-exempt: the licensor, watermark or licence page this check looks for
                 "ROBERTOFERRARO.ART watermark is not credit."),
        "screen_noncommercial_ok": st.column_config.TextColumn(
            "non-commercial (NC)", width="small",
            help="No promotional call to action and no paid or business context."),
        "screen_unmodified_ok": st.column_config.TextColumn(
            "unmodified (ND)", width="small",
            help="No crop, filter, added logo or text, no translation; signature intact."),
        "screen_outcome": st.column_config.TextColumn(
            "unclear kind", width="small",
            help="ambiguous = another look may settle it · nothing_to_assess = the "
                 "post is gone or carries no illustration, and never will be."),
        "screen_verdict": st.column_config.TextColumn("skill says", width="small",
                                                      help="Proposed by the check-ip skill — never a decision."),
        "screen_reason": st.column_config.TextColumn("why", width="large"),
        "poster_url": st.column_config.LinkColumn("who posted", display_text="profile ↗",
                                                  width="small"),
        "person": st.column_config.TextColumn("contact", width="medium"),
        "chat": st.column_config.TextColumn("outreach", width="medium"),
        "report": st.column_config.TextColumn("report", width="small"),
        "fixed": st.column_config.CheckboxColumn("fixed", width="small"),
        "title": st.column_config.TextColumn("page title", width="large"),
        "post_date": st.column_config.TextColumn("posted", width="small"),
        "match_type": st.column_config.TextColumn("match", width="small"),
        "source": st.column_config.TextColumn("platform", width="small"),
        "search_date": st.column_config.TextColumn("found", width="small"),
    }


def _render_last_apply() -> None:
    """Report the outcome of the Apply click that triggered this rerun, once."""
    last = st.session_state.pop("check-ip-last-apply", None)
    if last:
        if "error" in last:
            st.error(f"apply failed: {last['error']}")
        elif last["changed"] == 0:
            st.info("no edits to save")
        else:
            st.success(f"saved {last['changed']} row(s) · {last['flagged']} flagged as infringement")


_HOW_IT_WORKS = """\
### What this is

Every illustration I publish gets reverse-image-searched through Google Lens, and
every place it turns up lands in this store. This tab is where those findings get
judged: is this a legitimate share, or is someone using my work with the credit
stripped off?

**The verdict column is the decision.** `0` means "this is an infringement, act on
it"; `1` means "reviewed, acceptable". The `contact` / `outreach` / `report` /
`fixed` columns are the follow-up trail after a `0`.

### Where the rows come from

`tools.check_ip.run` uploads each illustration to Imgur once, runs a Google Lens search
against that URL, and records every match. Images already showing up a lot on
LinkedIn get re-searched every few days; the rest every six months. The run costs
one SerpAPI call per image, which is why the live run above is behind a toggle.

### What the skill does

`/check-ip` works the queue for you: it takes a batch of un-judged LinkedIn links,
opens each in a browser, and proposes a verdict with a reason and the poster's
profile. Its proposal shows in the **skill says** and **why** columns.

**The skill never decides and never contacts anyone.** It writes only its own
columns; the verdict and the whole follow-up trail stay mine. Worst case it
proposes something wrong and I overrule it here.

### The three licence conditions

My illustrations are published under **CC BY-NC-ND 4.0**, which is three
conditions that must *all* hold: **credit** me, **don't use it commercially**,
**don't modify it**. Each gets its own column, and each has four states —
`✅ met`, `❌ violated`, `🔍 could not establish`, or `— not assessed`.

**Neither of the last two is a pass.** The `⚠` column counts only the conditions
found *violated*, so a `0` there means "nothing proven wrong", not "compliant".
Only all three `✅ met` clears a post, which is what the *fully assessed and
compliant* filter lists.

The difference between the last two states is who acts next. `— not assessed`
means nobody looked: an earlier screening pass only ever asked whether the post
credited me, so most rows it touched carry two of them — the banner above says
how many, and the *not fully assessed* filter lists them for a re-screen.
`🔍 could not establish` means the screening pass did look and the post did not
say — typically whether the use was commercial, which a single post often
cannot answer. Re-screening those would return the same answer, so they leave
the queue and land in the *could not be established — my call* filter for me.

An `unclear` verdict comes in two kinds. `ambiguous` means another look may
settle it; `nothing_to_assess` means the post is gone or never carried an
illustration, so no look ever will — those are filtered out separately rather
than sitting in the re-screen pile forever.

### Duplicates

The same URL often matches several illustrations. Only the canonical row of each
group is shown, so one reused post is judged once rather than eleven times.

### Retired rows

Google Lens returns exact matches (the same file) and *similar* matches (something
that merely looks like it). Only the first is evidence of reuse: a similar match is
another artist working in the same minimalist idiom, and every one ever screened
came back `unclear`. They are no longer searched for, no longer queued and no
longer listed here — but they are **not deleted**, because each one cost a search
to find. The **retired** metric above is how many are being held back.
"""


def run() -> None:
    """Entry point — routed from ``tools/app/app.py``."""
    st.subheader("⚖️ check IP")

    if not review.store_exists():
        st.warning(
            "No store yet. The first search run creates it:\n\n"
            "```\n& .\\.venv\\Scripts\\python.exe -m tools.check_ip.run --dry-run\n```"
        )
        return

    with st.expander("ℹ️ how this works", expanded=False):
        st.markdown(_HOW_IT_WORKS)

    _render_header()
    _render_run_controls()
    _render_breakdown()
    st.divider()
    _render_table()
