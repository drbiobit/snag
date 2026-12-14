---
title: yt-dlp Flags
sidebar_position: 3
---

# yt-dlp Flags Reference

A reference for the yt-dlp command-line flags relevant to Snag, followed by
the complete upstream flag list. Full upstream documentation:
[github.com/yt-dlp/yt-dlp](https://github.com/yt-dlp/yt-dlp#readme).

## What Snag exposes

Every UI option maps to a flag assembled by `build_args` in `snag.py`:

| Snag option | yt-dlp flag(s) |
|-------------|----------------|
| Quality (best / 1080 / 720 / 480) | `-f bestvideo[height<=N]+bestaudio/best[height<=N]` |
| Output container (mp4/webm/mkv/mov) | `--merge-output-format` |
| Audio-only + format (mp3/m4a/wav/ogg/flac) | `-x --audio-format` |
| Audio bitrate | `--audio-quality` |
| Bulk download | `--yes-playlist` |
| Playlist item picker | `--playlist-items` |
| Playlist index mode (m3u/mkv/mp4) | `--playlist-index` |
| Output template (single videos) | `-o` (confined to the downloads folder) |
| Safe filenames | `--restrict-filenames` (always on) |
| Embed metadata | `--embed-metadata --embed-thumbnail --embed-chapters` |
| Subtitles | `--write-subs --sub-langs`, optionally `--embed-subs` |
| Clip trimming | `--download-sections start-end --force-keyframes-at-cuts` |
| Resume | `--continue --break-on-existing` |
| Fragment threads | `-N` |
| Cookies from browser | `--cookies-from-browser` |
| Thumbnails only | `--write-thumbnail --skip-download` |
| Preview (no download) | `-J`, with `--flat-playlist` for collections |

The remainder of this page is the full upstream reference for context.

---

## General options

| Flag | Description |
|------|-------------|
| `-h, --help` | Print help and exit |
| `--version` | Print version and exit |
| `-U, --update` | Update to the latest version |
| `--no-update` | Do not check for updates (default) |
| `--update-to [CHANNEL]@[TAG]` | Upgrade/downgrade to a specific version (stable, nightly, master) |
| `-i, --ignore-errors` | Ignore download and postprocessing errors |
| `--no-abort-on-error` | Continue with the next video on errors (default) |
| `--abort-on-error` | Abort on the first error |
| `--list-extractors` | List all supported extractors and exit |
| `--extractor-descriptions` | Print descriptions for all extractors |
| `--simulate` | Do not download or write anything |
| `--no-simulate` | Download even if printing/listing options are used |

## Video selection

| Flag | Description |
|------|-------------|
| `-I, --playlist-items SPEC` | Playlist indices to download; supports ranges (e.g. `1,3,5-10`, `1:3,7,-5::2`) |
| `--min-filesize SIZE` | Abort if the file is smaller than SIZE (e.g. 50k, 44.6M) |
| `--max-filesize SIZE` | Abort if the file is larger than SIZE |
| `--date DATE` | Only videos uploaded on this date (`YYYYMMDD`, or `now|today|yesterday[-N[day|week|month|year]]`) |
| `--datebefore DATE` | Only videos uploaded on or before this date |
| `--dateafter DATE` | Only videos uploaded on or after this date |
| `--match-filters FILTER` | Generic filter comparing output-template fields |
| `--no-match-filters` | Do not use any `--match-filters` (default) |
| `--break-match-filters FILTER` | Like `--match-filters` but stops on rejection |
| `--no-playlist` | Download only the video when the URL refers to both |
| `--yes-playlist` | Download the playlist when the URL refers to both |
| `--age-limit YEARS` | Only videos suitable for the given age |
| `--download-archive FILE` | Skip videos listed in the archive file; record downloaded IDs |
| `--no-download-archive` | Do not use an archive file (default) |
| `--max-downloads N` | Abort after downloading N files |
| `--break-on-existing` | Stop when encountering a file already in the archive |
| `--no-break-on-existing` | Do not stop on existing files (default) |
| `--skip-playlist-after-errors N` | Allowed failures before skipping the rest of the playlist |

## Download options

| Flag | Description |
|------|-------------|
| `-N, --concurrent-fragments N` | Concurrent DASH/HLS fragments (default 1) |
| `-r, --limit-rate RATE` | Maximum download rate (e.g. 50K, 4.2M) |
| `--throttled-rate RATE` | Rate below which throttling is assumed |
| `-R, --retries N` | Retries (default 10), or `infinite` |
| `--file-access-retries N` | Retries on file access errors (default 3) |
| `--fragment-retries N` | Retries per fragment (default 10) |
| `--retry-sleep [TYPE:]EXPR` | Sleep between retries |
| `--skip-unavailable-fragments` | Skip unavailable DASH/HLS/ISM fragments (default) |
| `--abort-on-unavailable-fragments` | Abort when a fragment is unavailable |
| `--keep-fragments` | Keep fragments after download |
| `--no-keep-fragments` | Delete fragments after download (default) |
| `--buffer-size SIZE` | Download buffer size (default 1024) |
| `--resize-buffer` | Automatically resize the buffer |
| `--playlist-random` | Download playlist items in random order |
| `--lazy-playlist` | Process playlist entries as received |
| `--no-lazy-playlist` | Process after the playlist is fully parsed (default) |
| `--hls-use-mpegts` | Use the mpegts container for HLS (default for live) |
| `--no-hls-use-mpegts` | Do not use mpegts |
| `--download-sections REGEX` | Download only matching chapters/sections |
| `--downloader [PROTO:]NAME` | External downloader (native, aria2c, axel, curl, ffmpeg, httpie, wget) |
| `--downloader-args NAME:ARGS` | Arguments for the external downloader |

## Filesystem options

| Flag | Description |
|------|-------------|
| `-a, --batch-file FILE` | File of URLs to download (`-` for stdin) |
| `--no-batch-file` | Do not read a batch file (default) |
| `-P, --paths [TYPES:]PATH` | Where files go (home, temp types) |
| `-o, --output [TYPES:]TEMPLATE` | Output filename template (see below) |
| `--output-na-placeholder TEXT` | Placeholder for unavailable fields (default "NA") |
| `--restrict-filenames` | ASCII filenames, no `&` or spaces |
| `--no-restrict-filenames` | Allow Unicode, `&`, spaces (default) |
| `--windows-filenames` | Force Windows-compatible filenames |
| `--no-windows-filenames` | Minimal sanitization (default) |
| `--trim-filenames LENGTH` | Limit filename length |
| `-w, --no-overwrites` | Never overwrite files |
| `--force-overwrites` | Overwrite everything (implies `--no-continue`) |
| `--no-force-overwrites` | Overwrite video only (default) |
| `-c, --continue` | Resume partial downloads (default) |
| `--no-continue` | Do not resume |
| `--part` | Use `.part` files (default) |
| `--no-part` | Write directly into the output file |
| `--mtime` / `--no-mtime` | Use / ignore Last-modified for file time (default: ignore) |
| `--write-description` | Write description to a `.description` file |
| `--write-info-json` | Write metadata to `.info.json` |
| `--write-playlist-metafiles` | Write playlist metadata alongside infojson (default) |
| `--clean-info-json` | Remove internal metadata from infojson (default) |
| `--write-comments` | Retrieve comments for infojson |
| `--load-info-json FILE` | Load video info from a previously written infojson |
| `--cookies FILE` | Netscape-format cookie file |
| `--no-cookies` | Ignore cookie files (default) |
| `--cookies-from-browser BROWSER` | Load cookies from a browser (brave, chrome, chromium, edge, firefox, opera, safari, vivaldi, whale, …) |
| `--no-cookies-from-browser` | Do not load browser cookies (default) |
| `--cache-dir DIR` | Cache location (default `${XDG_CACHE_HOME}/yt-dlp`) |
| `--no-cache-dir` | Disable filesystem caching |
| `--rm-cache-dir` | Delete all cache files |

## Format selection

| Flag | Description |
|------|-------------|
| `-f, --format FORMAT` | Format selector (see below) |
| `-S, --format-sort SORTORDER` | Sort formats by fields |
| `--format-sort-reset` | Disregard previous sort order |
| `--format-sort-force` | Force user sort order to take precedence |
| `--no-format-sort-force` | Some fields keep precedence (default) |
| `--video-multistreams` / `--no-video-multistreams` | Allow / restrict multiple video streams (default: one) |
| `--audio-multistreams` / `--no-audio-multistreams` | Allow / restrict multiple audio streams (default: one) |
| `--prefer-free-formats` | Prefer free containers |
| `--check-formats` | Ensure selected formats are downloadable |
| `--check-all-formats` | Check all formats |
| `-F, --list-formats` | List available formats |
| `--merge-output-format FORMAT` | Container for merged streams (avi, flv, mkv, mov, mp4, webm) |

Common format codes:

| Code | Meaning |
|------|---------|
| `best` | Best available |
| `bestaudio` / `ba` | Best audio |
| `bv*` / `b*` / `a*` | Best / any video / any audio |
| `bestvideo+bestaudio` | Best video and best audio, merged |
| `1080` / `720` / `540` | Resolution-capped selection |

## Post-processing options

| Flag | Description |
|------|-------------|
| `-x, --extract-audio` | Extract audio (requires ffmpeg) |
| `--audio-format FORMAT` | Target audio format (best, aac, alac, flac, m4a, mp3, opus, vorbis, wav) |
| `--audio-quality Q` | ffmpeg quality: 0 (best) to 10 (worst) VBR, or a bitrate like `128K` (default 5) |
| `--remux-video FORMAT` | Remux into another container |
| `--recode-video FORMAT` | Re-encode when necessary |
| `--postprocessor-args NAME:ARGS` | Arguments for postprocessors (Merger, ExtractAudio, Metadata, …) |
| `-k, --keep-video` | Keep the intermediate video file |
| `--post-overwrites` / `--no-post-overwrites` | Overwrite post-processed files (default: yes) |
| `--embed-subs` | Embed subtitles (mp4, webm, mkv) |
| `--embed-thumbnail` | Embed the thumbnail as cover art |
| `--embed-metadata` | Embed metadata (alias: `--add-metadata`) |
| `--embed-chapters` | Embed chapter markers (alias: `--add-chapters`) |
| `--embed-info-json` | Embed infojson in mkv/mka |
| `--parse-metadata FROM:TO` | Parse extra metadata fields |
| `--replace-in-metadata FIELDS REGEX REPLACE` | Regex-replace metadata text |
| `--xattrs` | Write metadata to xattrs |
| `--concat-playlist POLICY` | Concatenate playlist videos (never, always, multi_video) |
| `--fixup POLICY` | Auto-correct known faults |
| `--ffmpeg-location PATH` | Locate the ffmpeg binary |
| `--exec [WHEN:]CMD` | Run a command around the download |
| `--convert-subs FORMAT` | Convert subtitles (ass, lrc, srt, vtt) |
| `--convert-thumbnails FORMAT` | Convert thumbnails (jpg, png, webp) |
| `--split-chapters` | Split into files by chapters |
| `--remove-chapters REGEX` | Remove chapters matching a regex |
| `--force-keyframes-at-cuts` | Clean cut points (slower; re-encodes) |
| `--use-postprocessor NAME[:ARGS]` | Enable a plugin postprocessor |

MP3 examples:

```bash
# Basic conversion
yt-dlp -x --audio-format mp3 URL

# Highest quality (VBR best)
yt-dlp -x --audio-format mp3 --audio-quality 0 URL
```

## Thumbnail options

| Flag | Description |
|------|-------------|
| `--write-thumbnail` | Write the thumbnail to disk |
| `--write-all-thumbnails` | Write all thumbnail formats |
| `--list-thumbnails` | List available thumbnails |

## Subtitle options

| Flag | Description |
|------|-------------|
| `--write-subs` | Write subtitle files |
| `--write-auto-subs` | Write auto-generated subtitles |
| `--list-subs` | List available subtitles |
| `--sub-format FORMAT` | Format preference (e.g. `srt`, `ass/srt/best`) |
| `--sub-langs LANGS` | Languages to download (codes, regex, or `all`; `-` excludes) |

## Authentication options

| Flag | Description |
|------|-------------|
| `-u, --username` / `-p, --password` | Account credentials |
| `-2, --twofactor CODE` | Two-factor code |
| `-n, --netrc` | Use `.netrc` credentials |
| `--netrc-location PATH` / `--netrc-cmd CMD` | netrc file / credential command |
| `--video-password PASSWORD` | Video-specific password |
| `--ap-mso`, `--ap-username`, `--ap-password`, `--ap-list-mso` | Adobe Pass (TV provider) options |
| `--client-certificate`, `--client-certificate-key`, `--client-certificate-password` | Client certificate auth |

## Verbosity and simulation

| Flag | Description |
|------|-------------|
| `-q, --quiet` / `--no-quiet` | Quiet mode |
| `--no-warnings` | Ignore warnings |
| `-s, --simulate` | Do not download or write |
| `--skip-download` | Do not download, but write related files |
| `-O, --print [WHEN:]TEMPLATE` | Print fields or template output |
| `-j, --dump-json` / `-J, --dump-single-json` | Print JSON info (per video / per URL) |
| `--newline` | Print progress on new lines |
| `--no-progress` / `--progress` | Hide / show the progress bar |
| `--console-title` | Progress in the console titlebar |
| `--progress-template TEMPLATE` | Custom progress output |
| `--progress-delta SECONDS` | Time between progress outputs |
| `-v, --verbose` | Debug information |
| `--dump-pages` / `--write-pages` | Dump downloaded pages (base64 / files) |
| `--print-traffic` | Show HTTP traffic |

## Workarounds

| Flag | Description |
|------|-------------|
| `--encoding ENCODING` | Force an encoding (experimental) |
| `--legacy-server-connect` | Allow HTTPS without RFC 5746 |
| `--no-check-certificates` | Skip certificate validation |
| `--prefer-insecure` | Prefer unencrypted connections |
| `--add-headers FIELD:VALUE` | Custom HTTP headers |
| `--bidi-workaround` | Terminals lacking bidi support |
| `--sleep-requests`, `--sleep-interval`, `--max-sleep-interval`, `--sleep-subtitles` | Throttling sleeps |

## Extractor options

| Flag | Description |
|------|-------------|
| `--extractor-retries N` | Retries for extractor errors (default 3) |
| `--allow-dynamic-mpd` / `--ignore-dynamic-mpd` | Dynamic DASH manifests |
| `--hls-split-discontinuity` | Split HLS at discontinuities |
| `--extractor-args IE_KEY:ARGS` | Arguments for a specific extractor |

## SponsorBlock options

| Flag | Description |
|------|-------------|
| `--sponsorblock-mark CATS` | Create chapters for SponsorBlock categories |
| `--sponsorblock-remove CATS` | Remove SponsorBlock segments |
| `--sponsorblock-chapter-title TEMPLATE` | Chapter title template |
| `--no-sponsorblock` | Disable mark and remove |
| `--sponsorblock-api URL` | SponsorBlock API location |

## Output templates

`-o` templates define output filenames. Common fields:

`%(title)s`, `%(uploader)s`, `%(upload_date)s`, `%(id)s`, `%(duration)s`,
`%(ext)s`, `%(format_id)s`, `%(resolution)s`, `%(fps)s`, `%(filesize)s`,
`%(timestamp)s`.

```bash
# By uploader and title
-o "%(uploader)s/%(title)s.%(ext)s"

# Playlist with index
-o "%(playlist)s/%(playlist_index)s - %(title)s.%(ext)s"

# Date and ID
-o "%(upload_date)s/%(id)s - %(title)s.%(ext)s"
```

## Preset aliases

| Alias | Description |
|-------|-------------|
| `-t mp3` | Download as MP3, best quality |
| `-t aac` | Download as AAC |
| `-t mp4` | MP4, best video quality |
| `-t mkv` | MKV container |
| `-t sleep` | Sleep intervals between downloads |

## Quick reference

```bash
# Single video, best quality
yt-dlp -f best -o "downloads/%(title)s.%(ext)s" URL

# Playlist
yt-dlp --yes-playlist -f best -o "downloads/%(playlist)s/%(title)s.%(ext)s" URL

# Merge best video + audio into mp4
yt-dlp -f "bestvideo+bestaudio/best" --merge-output-format mp4 URL

# MP3 at 320 kbps
yt-dlp -x --audio-format mp3 --audio-quality 0 URL
```

## Environment variables

| Variable | Description |
|----------|-------------|
| `YTDLP_VERBOSE` | `1` for verbose output |
| `YTDLP_QUIET` | `1` for quiet mode |
| `YTDLP_NO_CACHE_DIR` | Disable caching |

## Additional resources

- [Official yt-dlp repository](https://github.com/yt-dlp/yt-dlp)
- [Supported sites](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md)
- [Changelog](https://github.com/yt-dlp/yt-dlp/blob/master/Changelog.md)