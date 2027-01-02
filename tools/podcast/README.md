# tools/podcast/ — episode package pipeline

Turns one raw two-track interview recording (Riverside: one video per speaker)
into the full episode package, locally. Nothing is published, posted,
scheduled or written to Notion. Past titles and LinkedIn intros (style examples)
are read from the Clips table of the local data service (`common/local_tables.py`).

This page is the module reference. **To take an episode from recording to
published, follow [`docs/podcast/podcast-runbook.md`](../../docs/podcast/podcast-runbook.md)**:
the ordered steps, who does each (code, LLM or owner), times and costs, the
publishing checklist and troubleshooting. The Podcast tab shows the same
runbook in its collapsed "How the podcast pipeline works" card.

```mermaid
flowchart LR
    Y[sync<br/>recorder sessions only] --> T
    T[transcribe<br/>whisper via hub] --> C[clean<br/>hub]
    T --> S[select<br/>hub]
    S --> P[copy<br/>hub]
    P --> D[edit<br/>whisper + hub]
    D --> R[render<br/>ffmpeg 1:1 + 9:16]
    R --> W{{owner review<br/>podcast tab}}
    W -->|feedback| X[revise<br/>hub + ffmpeg]
    X --> W
    C --> E[episode copy<br/>hub]
    E --> V[covers<br/>Pillow]
    W -->|all approved or dropped| V
    E --> K[package<br/>.docx + website HTML]
    W -->|all approved or dropped| K
    R --> Q[score<br/>hub]
```

## Run

```powershell
& .\.venv\Scripts\python.exe -m tools.podcast.podcast_pipeline "<episode folder>"
& .\.venv\Scripts\python.exe -m tools.podcast.podcast_pipeline "<episode folder>" --stages render,covers --force
& .\.venv\Scripts\python.exe -m tools.podcast.podcast_pipeline "<episode folder>" --status
```

`--status` runs and writes nothing: tracks found, each stage done / to run /
waiting for review, the review summary and the next stage (exit 2 when a
track is missing). The `/podcast` skill drives a whole episode with the owner
in a Claude Code session, following the runbook.

Or from the control panel's 🎙️ podcast tab: pick the episode, run, then review
each clip (both crops, the cover, the copy and its score), the cost table and
the package files.

**Review loop.** In the tab, each clip is approved, dropped, or sent back with
free-text feedback ("at 0:12 'happy' should be 'crappy'", "start at 'sleep'",
"no punch-ins", "title: why eight hours"). The same review can be recorded
from a terminal with `python -m tools.podcast.review_cli "<episode folder>" show |
approve N… | drop N… | pending N… | feedback N "<note>"`. `▶ apply feedback` runs the
`revise` stage, which re-renders only those clips as a new version (the old one
stays viewable) and puts them back up for review. `covers` and `package` wait
until every clip is approved or dropped, and leave dropped clips out;
`--unreviewed` runs them anyway.

Each stage writes into `<episode folder>/podcast package/` and is skipped when
its output already exists, so a run that dies resumes where it stopped.
`render` and `covers` are only "done" once every clip has its files, and they
keep the clips already on disk. `--force` redoes the selected stages.

## The episode folder

The episode facts are private, so they live next to the recording in an
`episode.json`, never in this repo. Generate it from the tracks in `video editing/`, then fill in what it
leaves as `TODO`:

```powershell
& .\.venv\Scripts\python.exe -m tools.podcast.init_episode "<episode folder>" --guest "Full Name" --adjective brilliant --link "LinkedIn=https://..."
```

It finds a recorder session (`recorder - <side> - <date time>.mp4`, the
`remote-ref` files are left to `sync`) or Riverside per-speaker downloads
(`riverside_<speaker>_raw-synced-video…` and the like; the speaker whose first
name is `podcast.host.first` is the host). It fills the tracks, `date` (the
recorder's file name, else the container's creation time, else the file
date), `start_s` 0 and `end_s` at the shorter track, `website_slug` from the
guest's name and `host_is_interviewee: false`; the guest's name, `adjective`,
pronoun and `links` come from flags or stay `TODO` placeholders, listed at the
end of the run. Two takes of one side (a stopped and restarted recording)
stop it with the candidates named: pick one with `--host-track` /
`--guest-track`. It never overwrites an existing `episode.json` without
`--force`. With `--from "<episode folder>"` the folder given first becomes a
separate **trial** episode that reads that folder's tracks by absolute path
(copying its `episode.json` facts when it has one), so a re-run of an episode
edited by hand writes its package, review and synced track into the trial
folder and never beside the original; see the runbook. The result looks like
this:

```json
{
  "guest": "Full Name", "guest_display": "Dr. Full Name", "guest_first": "Full",
  "guest_pronoun_possessive": "her",
  "tracks": {"guest": "video editing/<guest track>.mp4", "host": "video editing/<host track>.mp4"},
  "host_is_interviewee": false,
  "start_s": 196,
  "adjective": "brilliant", "date": "2024-03-28",
  "website_slug": "full-name", "youtube_url": "",
  "links": [{"label": "LinkedIn", "url": "https://..."}]
}
```

`tracks.host` is always the owner's own track, whoever asks the questions.
`host_is_interviewee: true` switches the clip and episode copy to first
person. `start_s` / `end_s` trim the pre-show chat before clip selection (the
cleaned transcript also starts there). The other keys are documented in
[`episode.py`](episode.py).

## Outputs

| Path in `podcast package/` | What |
|---|---|
| `transcript/words.json`, `turns.json`, `raw transcript.md` | word-timed transcript, both speakers |
| `transcript/clip_words.json` | each clip's caption words, review fixes applied |
| `<guest> - <host> - transcript.md` / `.txt` | the cleaned reading transcript |
| `clips.json`, `clips.md` | the 15 clips: times, title, Instagram caption, LinkedIn post, score, the edit (kept spans, 1:1 shots) and the caption review (scores, fixes, doubts) |
| `clips/1x1/`, `clips/9x16/`, `clips/covers/` | the rendered clips and their cover images |
| `episode_copy.json` | YouTube, website and thumbnail copy |
| `<guest> - <host>.docx` | the episode document (YouTube, clips, thumbnails, website text, links, thank-you note) |
| `<guest> - <host> - website.html` | the "Inspiring conversations" page, paste-ready for the site's text block |
| `<guest> - <host> (1920x1080)_thumbnail.png`, `_text.png` | the episode covers |
| `metrics.json`, `metrics.md`, `scores.json` | per-stage cost table and per-clip quality scores |
| `clips/versions/<NN>/v<N>/` | a revised clip's earlier version: both crops, the cover and its `clip.json` |
| `sync.json` | recorder sessions only: the guest → host offset, drift, how they were found, and the aligned tracks the episode now reads |

The review itself is `<episode folder>/review.json`, beside `episode.json`:
per clip its status (`pending`, `approved`, `changes`, `dropped`), version,
and every feedback round with the edits proposed, applied and left unhandled.

Large intermediates (WAVs, frames, caption files) go to `podcast.work_dir`
(default: the system temp folder), not to OneDrive.

## Stages

- **sync** (recorder sessions only): the two sides of a `tools/recorder/` session
  were recorded on two computers' clocks, so they start at different moments
  and drift apart. Each side's reference of the other voice (heard over the
  call) is cross-correlated (GCC-PHAT, 8 kHz, telephone band) against that
  voice's own full-quality track, near the start and near the end; with
  both references the call latency cancels (NTP-style), and the change
  between start and end is the clock drift. The guest track is re-timed once
  into `video editing/synced - guest.mp4` (shifted, stretched by the drift;
  the host track is the time base) and `sync.json` points the episode at it;
  `episode.json` is not rewritten. A window counts only when its peak clears
  8× the median correlation; when none does, the stage stops and names the
  ratios it got (a spoken clap at the start is the manual fallback). A
  session without reference files (Riverside) is taken as aligned.
- **transcribe**: each track goes to the whisper server on its own. Each
  microphone also hears the other speaker, so frames where the other track
  is much louder are muted first (the bleed gate). Whisper segments sitting on
  muted audio are dropped. A window where a 5-word phrase repeats 4+ times
  within two minutes is re-transcribed from the ungated audio: a whisper
  decoder loop repeats far more often than that, while real speech can repeat
  three times. Sub-word tokens (`" don"` + `"'t"`) are joined into words.
- **select**: the model sees numbered sentences and answers with sentence-id
  ranges, so every cut lands on a sentence boundary. Candidates that are too
  short, too long or overlapping are dropped in rank order.
- **copy**: title (lowercase, at most 5 words), LinkedIn hook + body + the
  fixed credit line and footer, and the templated Instagram caption.
- **edit**: per clip, the edit decisions. Caption words come from a whisper
  pass over the clip's own mixed audio (where both people talk at once the
  per-track pass can lose a sentence and drift seconds behind). An LLM then
  reviews every caption word in context (the minutes around the clip, the
  episode topic) and corrects what was misheard ("aim for hate" → "eight"
  in a talk about sleep); only fixes it is sure of are applied, guesses are
  listed as doubts. Jump cuts: silences are found on the audio, a pause over
  0.4 s shrinks to 0.24 s, a leading "And…/So, yeah…/But then…" is cut, and
  a short sound between two silences is cut as a filler when its words are
  fillers or when, carrying no word, an isolated decode hears only a filler
  (whisper writes almost no "um", and most such sounds turned out to be
  real words). The 1:1 camera plan follows whoever speaks (the louder
  track, for a turn of 1.5+ s of speech) and changes framing (punch in/out) at a jump cut or
  after 6 s on one framing.
- **render**: plays each clip's kept spans back to back, every audio span
  with a 10 ms fade in and out so cuts don't click, cut on the same 24 fps
  frames as the picture. 1:1 is each shot's speaker full frame at its
  framing; 9:16 stacks the owner on top of the guest. Captions are burned
  in (ASS), karaoke style: Sora ExtraBold, white with a black outline, a
  few words on screen and each word turning `#FDEC01` as it is said. H.264,
  loudness-normalised.
- **revise**: per clip with open feedback, the hub (`models.revise`) maps the
  notes onto a fixed set of edits: caption fixes, a new start or end word,
  cuts, extending the source span, shot speaker or framing, a new title, the
  Instagram caption, the LinkedIn hook or body. Every word or shot it names is
  checked against the clip first, and anything it cannot map is shown back as
  "not applied". Extending re-runs that clip's `edit` (decode and caption
  review); a new title renames the clip's files. Only the revised clips are
  re-rendered, and their cover waits for `covers`.
- **covers**: the episode thumbnail and text card, then one cover per clip:
  a frame from the first kept shot of the clip's speaker, so a cut opener
  never becomes the cover. The `.docx` and `clips.md` give each clip's cut
  length once it is edited.
- **score**: per clip, 1 to 5 on the rubric: hook in the first 3 s of the
  cut clip and self-contained idea (hub, text), caption accuracy (the
  review's score after its fixes; the word error rate against the
  independent per-track pass is kept as a hint), and framing of both crops
  (hub, one frame each; captions on the 9:16 seam are the house style and
  are not judged).

## Config (`config.json` → `podcast`)

`episodes_root`, `trials_root` (optional: trial folders the tab lists after
the episodes), `whisper_url`, `llm_hub_base_url`, `models` (hub alias per
role: `clean`, `select`, `copy`, `caption_review`, `revise`, `episode_copy`, `score`),
`llm_rates_usd_per_mtok` (list prices for the cost table: the hub runs
on the subscription, so the cost is a metered-API equivalent),
`clips_per_episode`, `clip_min_s` / `clip_max_s`, `style_episodes` (default 3: the
style examples come only from the newest N episodes, newest first), `video_encoder`, `fonts`,
`host` (name, headshot, brand mark), `linkedin_footer`, and
`notion.clips_db_id` + `notion.episodes_db_id`, the ids both tables have in the
local data service, for the style examples (the
Clips rows of the newest `style_episodes` dated episodes: the style improved
over time, so older episodes are left out). See `config/config_example.json`.
