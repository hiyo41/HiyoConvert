# Changelog

## 2.3.0 - 2026-12-18

### Changed

- **Originals are kept by default.** Deleting them is opt-in with
  `--delete-originals` (or `--no-keep`), so a mistyped CLI run cannot wipe a
  library. The confirm screen now requires an explicit `y`/`yes`.
- The CLI is stateless: it no longer inherits conversion settings saved by the
  menu (only flags you pass apply). `--config` still prints the saved ones.
- `--simplify` now keeps the song title from `Artist - Song`, not the artist.
- `--to` is case-insensitive (`--to MP3` works).

### Fixed

- `--normalize` no longer upsamples output to 192 kHz (and no longer breaks
  `.wma`); the output rate is pinned to the source and clamped per codec.
- Sample rate and channels are clamped to what the target codec supports:
  Opus snaps to 8/12/16/24/48 kHz, WMA gets ≤48 kHz and ≤2 channels, so
  96 kHz/5.1 sources and `--sample-rate 44100` to Opus stop failing.
- Opus quality no longer exceeds libopus's 256 kbps limit.
- URL downloads that already match the target format are moved instead of
  being reported SKIP and then deleted with the temp dir.
- Concurrent downloads use per-job temp directories; lookup ignores `.part`,
  `.ytdl` and `.info.json` sidecars; playlists are downloaded as playlists.
- Drag-and-drop and `path` arguments now reach the menu; `convert.sh` no
  longer `cd`s away from the caller's relative paths; `D:\` keeps its
  trailing separator through `convert.bat`.
- CLI `--dry-run` no longer clears the screen or waits for Enter.
- Progress bar keeps its two lines instead of overwriting itself, and is not
  drawn when output is redirected.
- `[Q]` in a submenu returns to the menu instead of quitting the app.
- An invalid output dir no longer crashes the menu (and dry-run does not
  create it).
- `simplify_name` no longer deletes CJK/kana titles.
- Colors are disabled when output is not a TTY; Windows VT mode is enabled.
- The error log falls back to the config or temp dir when cwd is read-only.
- Windows reserved names with extensions (`CON.foo`) are escaped.
- Unreadable directories and broken symlinks no longer abort a scan.
- `config.json` values of the wrong type fall back to defaults instead of
  crashing on startup.
- `setup.bat`: no forced elevation, works when launched from System32, detects
  the Microsoft Store Python stub, refreshes PATH correctly, verifies the
  ffmpeg download's SHA-256, and searches a bounded set of folders.
- `setup.sh`: installs all requested packages, no longer lets `set -e` kill
  its error handling, creates a `.venv` for PEP 668 systems, fixes the Fedora
  RPM Fusion URL, checks curl/pip failures, and `hiyo-convert.py` has a
  shebang.

### Added

- CLI URL input: `python hiyo-convert.py "https://youtu.be/..." --to mp3`.
- `--no-normalize`, `--no-strip-meta`, `--no-simplify`, `--no-dry-run`,
  `--no-keep` and `--delete-originals`.
- Exit code 130 on Ctrl+C.
- Tests for all of the above (148 total).

## 2.2.0 - 2026-11-18

### Fixed

- Downloaded titles are sanitized before becoming filenames; `/`, `:`, `?`
  and other invalid characters can no longer break paths or escape the
  output directory.
- `--dry-run` no longer creates output directories.
- Two sources that map to the same output name are reserved in memory, so
  `--simplify` can no longer make two ffmpeg jobs write the same file.
- Spotify URLs now resolve through Spotify's public embed page instead of
  yt-dlp (which has no Spotify extractor). Track, album and playlist URLs work.
- YouTube playlist URLs download every entry instead of returning one
  non-existent path.
- URL mode no longer flips the saved `keep` setting permanently.
- Ctrl+D / EOF while entering URLs now aborts cleanly instead of looping.
- Same-format conversions are skipped by default; `--force` re-encodes.

### Added

- Persistent UI language; `[L]` changes it from the menu.
- `--force` for deliberate same-format re-encodes.
- CI on Windows and Linux (Python 3.11 and 3.13), Ruff, Dependabot.
  Runs once per branch (push to `main` plus PRs) and cancels superseded runs.
- Dependencies: yt-dlp 2026.10.26+, ruff 0.17.5+, checkout/setup-python v7.
- LICENSE file and accurate README.
- `test_v22.py` regression tests for the fixes above.
