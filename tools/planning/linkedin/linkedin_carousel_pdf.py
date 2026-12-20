"""Locate the PDF for a LinkedIn carousel post.

A carousel post in Notion points at a folder under
``<thread_root>/<books|monographic|individual illustrations with parts>/``.
Folder naming is approximate (e.g. the post is ``LI - failure and success 04``
and the folder is ``monographic thread - failure and success 4``), so we
strip common thread/book prefixes and fuzzy-match folder basenames against the
normalized post title.

Public API:

* ``locate_pdf(post_title, carousel_cfg) -> CarouselDoc``
    - Resolves to the best-scoring folder when its match ratio meets
      ``fuzzy_min_ratio``. Raises ``FileNotFoundError`` when no candidate
      folders exist, when the best match falls below ``fuzzy_min_ratio``
      (blocking an unrelated PDF upload), or when the matched folder contains
      no PDF.
* ``CarouselDoc`` holds the resolved ``pdf_path`` and the ``doc_title``
  (filename stem, truncated to ``doc_title_max_chars`` if needed).
* ``load_pdf_pages(doc) -> CarouselDoc`` reads the whole PDF, refuses one that
  is still an online-only cloud placeholder, truncated or pageless, and
  returns the doc with ``pdf_bytes`` and ``page_count`` filled. The scheduler
  uploads exactly those bytes and checks LinkedIn's count against
  ``page_count``.

Pure module — no I/O outside the local filesystem.
"""

from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from pathlib import Path
from typing import Optional

from pypdf import PdfReader

logger = logging.getLogger("linkedin_carousel_pdf")

# Strip common post/folder prefixes ("LI - ", "book - ", "book thread - ",
# "monographic thread - ") so fuzzy comparison scores only the topical name.
_PREFIX_RE = re.compile(
    r"^\s*(?:(?:li|monographic\s+thread|book\s+thread|book)\s*[-–—:]\s*)+",
    re.I,
)
# Windows file attributes a cloud-sync client (iCloud Drive, OneDrive) sets on
# an online-only placeholder: OFFLINE | RECALL_ON_OPEN | RECALL_ON_DATA_ACCESS.
# Reading such a file asks the client to download it, and a stalled client
# can hand back fewer bytes than the file holds.
_CLOUD_PLACEHOLDER_ATTRS = 0x1000 | 0x40000 | 0x400000
# A PDF ends with an ``%%EOF`` marker; readers look for it near the end, so a
# copy cut short of it is truncated.
_EOF_MARKER = b"%%EOF"
_EOF_SEARCH_BYTES = 1024
_DEFAULT_SUBFOLDERS = (
    "books",
    "monographic",
    "individual illustrations with parts",
)


@dataclass
class CarouselDoc:
    """Resolved PDF + the title LinkedIn should show on the document.

    ``doc_title`` is the source PDF's filename stem, truncated to
    ``doc_title_max_chars`` if longer; ``truncated`` lets the caller log
    a warning when truncation actually happened.
    """

    pdf_path: Path
    doc_title: str
    folder_match_ratio: float
    matched_folder: Path
    truncated: bool
    pdf_bytes: Optional[bytes] = None
    page_count: Optional[int] = None


def _normalize(text: str) -> str:
    """Lowercase, strip common prefixes, collapse punctuation and leading zeros."""
    s = _PREFIX_RE.sub("", text or "")
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return re.sub(r"\b0+(\d+)\b", r"\1", s)


def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, _normalize(a), _normalize(b)).ratio()


def _candidate_folders(root: Path, subfolders: list[str]) -> list[Path]:
    """Yield every immediate subdirectory under each configured branch."""
    out: list[Path] = []
    for sub in subfolders:
        branch = root / sub
        if not branch.exists() or not branch.is_dir():
            logger.warning("⚠️ Carousel branch missing: %s", branch)
            continue
        for child in branch.iterdir():
            if child.is_dir():
                out.append(child)
    return out


def _pick_best_pdf(folder: Path, post_title: str) -> Path:
    """From the PDFs in `folder`, prefer the one whose stem best matches the post title."""
    pdfs = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".pdf")
    if not pdfs:
        raise FileNotFoundError(f"No .pdf inside matched folder: {folder}")
    if len(pdfs) == 1:
        return pdfs[0]
    pdfs.sort(key=lambda p: _ratio(post_title, p.stem), reverse=True)
    logger.info(
        "📎 Folder %s has %d PDFs; picked %s by stem similarity.",
        folder.name, len(pdfs), pdfs[0].name,
    )
    return pdfs[0]


def locate_pdf(post_title: str, carousel_cfg: dict) -> CarouselDoc:
    """Find the carousel PDF for ``post_title`` per ``carousel_cfg``.

    ``carousel_cfg`` shape (from ``config.json`` ``linkedin.carousel``):
      - ``thread_root``: filesystem path (string) — the parent of the
        ``books``/``monographic``/``individual illustrations with parts``
        branches.
      - ``subfolders``: list of branch names to scan, e.g.
        ``["books", "monographic", "individual illustrations with parts"]``.
      - ``fuzzy_min_ratio``: float — hard minimum similarity ratio; below it
        ``FileNotFoundError`` is raised so an unrelated PDF is never uploaded.
      - ``doc_title_max_chars``: int — LinkedIn truncates very long doc
        titles, so we pre-truncate with a warning.
    """
    if not post_title:
        raise ValueError("Carousel post has no title to match against.")

    root = Path(carousel_cfg["thread_root"])
    if not root.exists():
        raise FileNotFoundError(f"Carousel thread_root does not exist: {root}")

    subfolders = list(carousel_cfg.get("subfolders") or _DEFAULT_SUBFOLDERS)
    candidates = _candidate_folders(root, subfolders)
    if not candidates:
        raise FileNotFoundError(
            f"No candidate folders under {root} (subfolders={subfolders})"
        )

    scored = sorted(
        ((_ratio(post_title, c.name), c) for c in candidates),
        key=lambda x: x[0],
        reverse=True,
    )
    best_ratio, best_folder = scored[0]

    # Fail loudly below the minimum similarity floor so a missing folder or
    # unconfigured branch never silently uploads an unrelated PDF.
    min_ratio = float(carousel_cfg.get("fuzzy_min_ratio", 0.6))
    if best_ratio < min_ratio:
        runners_up = ", ".join(f"{c.name} ({r:.2f})" for r, c in scored[:3])
        raise FileNotFoundError(
            f"Carousel title {post_title!r} has no folder match >= {min_ratio:.2f} "
            f"under {root} (subfolders={subfolders}); best match "
            f"{best_folder.name!r} scored {best_ratio:.2f}. Top candidates: {runners_up}"
        )

    pdf = _pick_best_pdf(best_folder, post_title)
    stem = pdf.stem
    max_chars = int(carousel_cfg.get("doc_title_max_chars", 50))
    truncated = len(stem) > max_chars
    doc_title = stem[:max_chars] if truncated else stem
    if truncated:
        logger.warning(
            "✂️ Document title %d>%d chars — truncated %r → %r",
            len(stem), max_chars, stem, doc_title,
        )

    logger.info(
        "📎 Carousel %r → folder %s (ratio %.2f), pdf %s, doc_title %r",
        post_title, best_folder.name, best_ratio, pdf.name, doc_title,
    )
    return CarouselDoc(
        pdf_path=pdf,
        doc_title=doc_title,
        folder_match_ratio=best_ratio,
        matched_folder=best_folder,
        truncated=truncated,
    )


def _placeholder_attrs(path: Path) -> int:
    """The cloud-placeholder attribute bits set on ``path`` (always 0 off Windows)."""
    return getattr(path.stat(), "st_file_attributes", 0) & _CLOUD_PLACEHOLDER_ATTRS


def count_pdf_pages(data: bytes, name: str) -> int:
    """Return the page count of the PDF in ``data``; raise ``RuntimeError`` if it has none.

    Refuses a file cut short of its ``%%EOF`` marker before parsing, because a
    lenient parser can still count the pages of a truncated copy.
    """
    if _EOF_MARKER not in data[-_EOF_SEARCH_BYTES:]:
        raise RuntimeError(
            f"Carousel PDF {name!r} ({len(data)} bytes) has no %%EOF marker at its end: "
            f"the file is truncated or not a PDF. Refusing to upload it."
        )
    try:
        pages = len(PdfReader(io.BytesIO(data)).pages)
    except Exception as err:
        raise RuntimeError(
            f"Carousel PDF {name!r} could not be read ({type(err).__name__}: {err}). "
            f"Refusing to upload it."
        ) from err
    if pages < 1:
        raise RuntimeError(f"Carousel PDF {name!r} has 0 pages. Refusing to upload it.")
    return pages


def load_pdf_pages(doc: CarouselDoc) -> CarouselDoc:
    """Read ``doc.pdf_path`` whole and return ``doc`` with its bytes and page count.

    The read is what downloads an online-only cloud file, so the placeholder
    attributes are checked again after it: still set, or fewer bytes read than
    the file's size, means the local copy is not complete.
    """
    path = doc.pdf_path
    if _placeholder_attrs(path):
        logger.info("☁️ %s is online-only; reading it downloads a local copy.", path.name)
    data = path.read_bytes()
    size = path.stat().st_size
    if len(data) != size:
        raise RuntimeError(
            f"Carousel PDF {path.name!r} read {len(data)} of {size} bytes: the local copy "
            f"is incomplete. Refusing to upload it."
        )
    if _placeholder_attrs(path):
        raise RuntimeError(
            f"Carousel PDF {path.name!r} is still online-only after reading it: the cloud "
            f"client did not download it. Make it available offline, then re-run."
        )
    pages = count_pdf_pages(data, path.name)
    logger.info("📄 Carousel PDF %s: %d pages, %d bytes, local copy complete.",
                path.name, pages, size)
    return replace(doc, pdf_bytes=data, page_count=pages)


__all__ = ["CarouselDoc", "count_pdf_pages", "load_pdf_pages", "locate_pdf"]
