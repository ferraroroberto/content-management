"""Podcast episode pipeline: raw two-track recording → cleaned transcript,
styled 1:1 + 9:16 clips with copy, covers, episode document and website page.

Entry point is ``python -m tools.podcast.podcast_pipeline``; the Streamlit surface
is ``tools/app/tab_podcast.py``. Episode facts (guest name, tracks, roles) live in a
local ``episode.json`` next to the recording, never in this public repo.
"""
