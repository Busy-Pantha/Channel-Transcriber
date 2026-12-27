#!/usr/bin/env python3
"""Transcribe a single video or a whole YouTube channel/playlist, TikTok or Instagram profile.

Paste a link; every video found is transcribed. Re-run the same link to resume, retry
failures and pick up new uploads.
"""
import argparse, csv, gc, json, os, re, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.parse import urlparse

YTDLP = [sys.executable, "-m", "yt_dlp"]
GALLERY = [sys.executable, "-m", "gallery_dl"]
FIELDS = ["id", "title", "url", "date", "views", "likes", "duration", "source", "status"]
_model = None


HOME = Path(__file__).resolve().parent
ENV = HOME / "transcriber_env"
PACKAGES = ["yt-dlp[default]", "faster-whisper", "gallery-dl", "deno"]
CHUNK_SECONDS = 600  # audio is processed 10 minutes at a time to cap memory


def bootstrap():
    """Create a private environment next to this file on first run, then restart inside it."""
    bindir = ENV / ("Scripts" if os.name == "nt" else "bin")
    python = bindir / ("python.exe" if os.name == "nt" else "python")
    if Path(sys.prefix).resolve() == ENV.resolve():
        os.environ["PATH"] = str(bindir) + os.pathsep + os.environ.get("PATH", "")
        return
    marker = ENV / "installed.ok"
    if not marker.exists():
        print("First run: installing free tools (a few minutes)...", flush=True)
        subprocess.run([sys.executable, "-m", "venv", str(ENV)], check=True)
        subprocess.run([str(python), "-m", "pip", "install", "-U"] + PACKAGES, check=True)
        marker.touch()
    elif "--update" in sys.argv:
        subprocess.run([str(python), "-m", "pip", "install", "-U"] + PACKAGES, check=True)
    sys.exit(subprocess.run([str(python), str(Path(__file__).resolve())] + sys.argv[1:]).returncode)


def audio_chunks(path):
    """Decode audio piece by piece instead of loading a whole long video into RAM."""
    import av
    import numpy as np
    buf, limit = bytearray(), CHUNK_SECONDS * 16000 * 2
    with av.open(str(path)) as c:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        def frames():
            for frame in c.decode(audio=0):
                yield from resampler.resample(frame)
            yield from resampler.resample(None)
        for frame in frames():
            buf += frame.to_ndarray().tobytes()
            while len(buf) >= limit:
                yield np.frombuffer(bytes(buf[:limit]), np.int16).astype(np.float32) / 32768
                del buf[:limit]
    if buf:
        yield np.frombuffer(bytes(buf), np.int16).astype(np.float32) / 32768


def platform(url):
    host = urlparse(url).netloc.lower().split(":")[0]
    for name, domains in (("youtube", ("youtube.com", "youtu.be")), ("tiktok", ("tiktok.com",)),
                          ("instagram", ("instagram.com",))):
        if any(host == d or host.endswith("." + d) for d in domains):
            return name
    sys.exit("Please paste a YouTube, TikTok or Instagram link.")


def listing_urls(url, site):
    """A YouTube channel is split into its three tabs so nothing is missed."""
    parts = [p for p in urlparse(url).path.split("/") if p]
    if site == "youtube" and parts:
        n = 1 if parts[0].startswith("@") else 2 if parts[0] in ("channel", "c", "user") else 0
        rest = parts[n:]
        if n and len(parts) >= n and (not rest or rest[0] in ("videos", "shorts", "streams", "featured")):
            base = "https://www.youtube.com/" + "/".join(parts[:n])
            return [f"{base}/{t}" for t in ("videos", "shorts", "streams")]
    return [url]


def folder_name(url):
    u = urlparse(url)
    text = u.path + ("_" + u.query if re.search(r"(^|&)(v|list)=", u.query) else "")
    text = re.sub(r"/(videos|shorts|streams|featured|reels)/?$", "", text)
    return re.sub(r"[^\w@-]+", "_", text).strip("_") or "output"


def cookies(a):
    return ["--cookies-from-browser", a.browser] if a.browser else []


def list_videos(url, site, a, problems):
    found = {}
    for u in listing_urls(url, site):
        r = subprocess.run(YTDLP + ["--flat-playlist", "--no-playlist", "--dump-json", "--sleep-requests", "1"]
                           + cookies(a) + [u], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode and "does not have a" not in r.stderr:
            problems.append(f"Listing {u} had errors: {r.stderr.strip()[-300:]}")
        for line in r.stdout.splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            found[d["id"]] = {"title": d.get("title") or d["id"], "url": d.get("webpage_url") or d.get("url"),
                              "views": d.get("view_count"), "duration": d.get("duration")}
    return found


def list_instagram(url, a, media, problems):
    """Instagram has to be downloaded to be listed. Videos stay in media/."""
    parts = [p for p in urlparse(url).path.split("/") if p]
    if not parts:
        sys.exit("Paste a profile, reel or post link.")
    single = parts[0] in ("p", "reel", "tv") or (len(parts) > 2 and parts[1] in ("p", "reel"))
    targets = [url] if single else [f"https://www.instagram.com/{parts[0]}/{t}/" for t in ("reels", "posts")]
    for t in targets:
        cmd = GALLERY + cookies(a) + ["-D", str(media), "-f", "{post_shortcode}_{num}.{extension}",
                                      "--write-metadata", "--filter", "extension == 'mp4'",
                                      "--sleep-request", "3-8", t]
        if subprocess.run(cmd).returncode:
            problems.append(f"Instagram download of {t} reported errors (see messages above)")
    found = {}
    for f in sorted(media.glob("*.mp4")):
        side = Path(f"{f}.json")
        d = json.loads(side.read_text(encoding="utf-8")) if side.exists() else {}
        cap = (d.get("description") or "").strip()
        found[f.stem] = {"title": cap.split("\n")[0][:100] or f.stem, "url": d.get("post_url", ""),
                         "description": cap, "date": str(d.get("post_date") or d.get("date") or "")[:10],
                         "likes": d.get("likes"), "file": f}
    return found


def parse_json3(path):
    events = json.loads(path.read_text(encoding="utf-8")).get("events", [])
    text = " ".join("".join(s.get("utf8", "") for s in e.get("segs", [])) for e in events)
    return " ".join(text.split())


def fetch_info_and_captions(vid, m, site, a, tmp):
    cmd = YTDLP + ["--skip-download", "--no-playlist", "--write-info-json", "--sleep-requests", "1",
                   "-o", str(tmp / f"{vid}.%(ext)s")] + cookies(a)
    if site == "youtube" and not a.whisper_only:
        cmd += ["--write-subs", "--write-auto-subs", "--sub-format", "json3",
                "--sub-langs", a.lang or "en,en-US,en-GB,.*-orig"]
    subprocess.run(cmd + [m["url"]], capture_output=True)
    info = tmp / f"{vid}.info.json"
    if info.exists():
        d = json.loads(info.read_text(encoding="utf-8"))
        date = d.get("upload_date") or ""
        m.update(title=d.get("title") or m["title"], description=d.get("description") or "",
                 date=f"{date[:4]}-{date[4:6]}-{date[6:]}" if date else "",
                 views=d.get("view_count"), likes=d.get("like_count"), duration=d.get("duration"))
    # original-language captions first, so a translation is never preferred
    subs = sorted(tmp.glob(f"{vid}.*.json3"), key=lambda p: "-orig" not in p.name)
    for s in subs:
        text = parse_json3(s)
        if text:
            return text
    return ""


def whisper_text(vid, m, a, tmp):
    global _model
    audio = m.get("file")
    if not audio:
        r = subprocess.run(YTDLP + cookies(a) + ["--no-playlist", "-f", "bestaudio/best",
                           "-o", str(tmp / f"{vid}.audio.%(ext)s"), m["url"]],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        files = list(tmp.glob(f"{vid}.audio.*"))
        if r.returncode or not files:
            raise RuntimeError(r.stderr.strip()[-300:] or "nothing downloaded")
        audio = files[0]
    if _model is None:
        from faster_whisper import WhisperModel
        _model = WhisperModel(a.model, device="cpu", compute_type="int8",
                              cpu_threads=min(4, os.cpu_count() or 2), num_workers=1)
    text = []
    for chunk in audio_chunks(audio):
        segments, _ = _model.transcribe(chunk, vad_filter=True, beam_size=1, language=a.speech_lang,
                                        condition_on_previous_text=False)
        text.extend(s.text.strip() for s in segments)
        del chunk, segments
        gc.collect()
    return " ".join(text).strip()


def transcribe_one(vid, m, site, a, path):
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        text = "" if site == "instagram" else fetch_info_and_captions(vid, m, site, a, tmp)
        source = "captions"
        if not text:
            text, source = whisper_text(vid, m, a, tmp), "whisper"
    m["source"] = source
    head = {"Title": m["title"].replace("\n", " "), "URL": m["url"], "Date": m.get("date"),
            "Views": m.get("views"), "Likes": m.get("likes"), "Seconds": m.get("duration"), "Source": source}
    body = "\n".join(f"{k}: {v}" for k, v in head.items() if v not in (None, ""))
    body += f"\n\n## Transcript\n{text or '(no speech detected)'}\n"
    if m.get("description"):
        body += f"\n## Description\n{m['description']}\n"
    part = path.with_suffix(".part")
    part.write_text(body, encoding="utf-8")
    part.replace(path)  # a half-written file never counts as done


def write_outputs(out, videos):
    with (out / "videos.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows({"id": k, **v} for k, v in videos.items())
    for old in out.glob("all_transcripts_*.md"):
        old.unlink()
    chunk, size, n = [], 0, 1
    files = sorted((out / "transcripts").glob("*.txt"))
    for i, f in enumerate(files):
        text = f.read_text(encoding="utf-8")
        chunk.append(text)
        size += len(text)
        if size > 400_000 or i == len(files) - 1:  # parts small enough to upload
            (out / f"all_transcripts_{n:03}.md").write_text("\n\n---\n\n".join(chunk), encoding="utf-8")
            chunk, size, n = [], 0, n + 1


def main():
    bootstrap()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("url", nargs="?")
    p.add_argument("--out", type=Path, help="default: output/<channel name>")
    p.add_argument("--limit", type=int, help="only the first N videos (testing)")
    p.add_argument("--model", default="base", help="tiny, base, small, medium, large-v3")
    p.add_argument("--lang", help="caption language(s), e.g. ko or es")
    p.add_argument("--whisper-only", action="store_true", help="ignore YouTube captions")
    p.add_argument("--browser", help="use login cookies from firefox, chrome, edge...")
    p.add_argument("--speech-lang", help="language spoken, e.g. en (default: auto-detect)")
    p.add_argument("--update", action="store_true", help="update the downloaders")
    a = p.parse_args()

    url = (a.url or input("Paste a link: ")).strip().strip("\"'")
    if not url.startswith("http"):
        url = "https://" + url
    site = platform(url)
    out = a.out or HOME / "output" / f"{site}_{folder_name(url)}"
    (out / "transcripts").mkdir(parents=True, exist_ok=True)

    delete = site == "instagram" and input(
        "Delete each video after transcribing it? (y/n): ").strip().lower() in ("y", "yes")
    problems = []
    print("Listing videos (large channels take a while)...", flush=True)
    videos = (list_instagram(url, a, out / "media", problems) if site == "instagram"
              else list_videos(url, site, a, problems))
    if a.limit:
        videos = dict(list(videos.items())[: a.limit])
    if not videos:
        sys.exit("\n".join(["Nothing found."] + problems))
    print(f"Found {len(videos)} videos. Saving to {out.resolve()}", flush=True)

    for attempt in (1, 2):
        streak = 0
        for i, (vid, m) in enumerate(videos.items(), 1):
            path = out / "transcripts" / f"{vid}.txt"
            if path.exists():
                m["status"] = "ok"
                if delete and m.get("file"):
                    m["file"].unlink(missing_ok=True)  # already transcribed
                saved = path.read_text(encoding="utf-8").split("\n\n")[0]
                h = dict(x.split(": ", 1) for x in saved.splitlines() if ": " in x)
                for key, label in (("date", "Date"), ("views", "Views"), ("likes", "Likes"),
                                   ("duration", "Seconds"), ("source", "Source")):
                    if label in h:
                        m[key] = h[label]
                continue
            print(f"[{i}/{len(videos)}] {m['title'][:70]}", flush=True)
            try:
                transcribe_one(vid, m, site, a, path)
                m["status"], streak = "ok", 0
                if delete and m.get("file"):
                    m["file"].unlink(missing_ok=True)  # delete after transcribing
            except ImportError:
                sys.exit("Missing package. Delete the transcriber_env folder and run again.")
            except Exception as e:
                m["status"], streak = f"failed: {e}", streak + 1
                print("  " + m["status"], flush=True)
                if streak >= 8:
                    problems.append("Stopped after 8 failures in a row (likely blocked or rate-limited). "
                                    "Wait a few hours and run the same link again.")
                    break
        write_outputs(out, videos)
        if streak >= 8 or all(v.get("status") == "ok" for v in videos.values()):
            break
        if attempt == 1:
            print("Retrying failed videos in 60 seconds...", flush=True)
            time.sleep(60)

    ok = sum(v.get("status") == "ok" for v in videos.values())
    for x in problems:
        print("WARNING:", x)
    done = ok == len(videos) and not problems and not a.limit
    print(f"\n{'COMPLETE' if done else 'PARTIAL'}: {ok} of {len(videos)} listed videos transcribed.")
    if not done:
        print("Run the same link again to retry. Details are in videos.csv.")


if __name__ == "__main__":
    main()
