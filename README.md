# Transcriber

Paste a YouTube, TikTok or Instagram link and get text transcripts of the videos.

## Features

- Works on a single video or a whole channel, playlist or profile
- Uses YouTube captions when available
- Transcribes on your own computer otherwise (faster-whisper)
- Run the same link again to resume, retry failures and pick up new uploads
- Can delete downloaded Instagram videos after transcribing them

## Requirements

- Python 3.10 or newer
- An internet connection
- Free disk space (for the tools, the speech model and any downloaded videos)
- For Instagram: Firefox, logged in to Instagram

## Quick start

Windows:

    py transcriber.py "LINK" --limit 1

Mac and Linux:

    python3 transcriber.py "LINK" --limit 1

For Instagram, add `--browser firefox`.

The first run installs the needed packages into a `transcriber_env` folder. The speech model is downloaded the first time a video has to be transcribed locally. Both can take a few minutes.

Remove `--limit 1` to process everything.

## Options

| Option | What it does |
| --- | --- |
| `--limit N` | Only the first N videos (for testing) |
| `--model NAME` | Speech model: `tiny`, `base` (default), `small`, `medium`, `large-v3` |
| `--lang CODE` | YouTube caption language, e.g. `ko` or `es` |
| `--speech-lang CODE` | Language spoken, e.g. `en` (default: auto-detect) |
| `--whisper-only` | Ignore YouTube captions |
| `--browser NAME` | Use login cookies from `firefox`, `chrome`, `edge`, etc. |
| `--out FOLDER` | Where to save (default: `output/<site and channel name>`) |
| `--update` | Update the installed tools |

## Output

- `transcripts/`: one text file per video
- `videos.csv`: list of videos with details and status
- `all_transcripts_001.md`: transcripts combined, split into several files if large
- `media/`: downloaded videos (Instagram only)

## Limitations

- Cannot get private or deleted content
- Sites may rate-limit or block you
- Transcripts can contain mistakes
- Text shown on screen is not captured
- Tested with YouTube and Instagram. TikTok support is untested.

## Responsible use

Automated downloading can break a platform's terms and get your account restricted. Transcripts belong to the videos' creators, so do not republish them without permission.

## Troubleshooting

- **`Permission denied` with Edge:** Edge is locking its cookies. Use `--browser firefox` instead.
- **`DPAPI` error:** the browser's cookies are encrypted and cannot be read. Use `--browser firefox` instead.
- **`py` is not recognized:** install Python from python.org, then open a new terminal window. You can also try `python` instead of `py`.
- **Missing package:** delete the `transcriber_env` folder and run again.

## Credits

Built on [yt-dlp](https://github.com/yt-dlp/yt-dlp), [gallery-dl](https://github.com/mikf/gallery-dl) and [faster-whisper](https://github.com/SYSTRAN/faster-whisper).

## License

MIT. See the `LICENSE` file.
