"""Local media rendering MVP; no network or paid providers."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PRESETS = {
    "natural-documentary-v1": "eq=contrast=1.03:saturation=1.0",
    "premium-brand-v1": "eq=contrast=1.06:saturation=1.03",
    "midnight-signature-v1": "eq=contrast=1.08:saturation=0.95",
}
FORMATS = {"source": None, "9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080)}
EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".jpg", ".jpeg", ".png", ".webp"}
IMAGES = {".jpg", ".jpeg", ".png", ".webp"}

def capabilities():
    return {
        "ffmpeg": {"available": bool(shutil.which("ffmpeg") and shutil.which("ffprobe")), "external_transfer": False},
        "frame_extraction": {"available": bool(shutil.which("ffmpeg")), "external_transfer": False},
        "scene_detection": {"available": bool(shutil.which("ffmpeg")), "external_transfer": False, "method": "ffmpeg scene filter"},
        "silence_detection": {"available": bool(shutil.which("ffmpeg")), "external_transfer": False, "method": "ffmpeg silencedetect"},
        "speech_transcription": {"available": False, "external_transfer": False, "reason": "No authorized local transcription engine configured"},
        "kling": {"available": False, "reason": "External runtime adapter not implemented"},
        "descript": {"available": False, "reason": "External runtime adapter not implemented"},
        "capcut": {"available": False, "reason": "Manual handoff only"},
    }

def run(args, timeout=300):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode:
        raise ValueError("Media tool failed: " + result.stderr[-1800:])
    return result.stdout

def run_full(args, timeout=300):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)

def local_source(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file() or path.suffix.lower() not in EXTENSIONS:
        raise ValueError("Expected a supported local image or video file")
    return path

def probe(path):
    path = local_source(path)
    data = json.loads(run(["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-show_format", "-show_streams", "-of", "json", str(path)], 30))
    if not any(s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic") for s in data.get("streams", [])):
        raise ValueError("No image or video stream found")
    return data

def stream(data, kind):
    return next((s for s in data.get("streams", []) if s.get("codec_type") == kind and not s.get("disposition", {}).get("attached_pic")), None)

def filters(preset, aspect, image=False):
    if preset not in PRESETS or aspect not in FORMATS:
        raise ValueError("Unknown preset or aspect ratio")
    result = [PRESETS[preset]]
    if FORMATS[aspect]:
        w, h = FORMATS[aspect]
        result += [f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2", f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2", "setsar=1"]
    elif not image:
        result += ["scale=trunc(iw/2)*2:trunc(ih/2)*2"]
    return ",".join(result)

def digest(path):
    with Path(path).open("rb") as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
        return h.hexdigest()

def media_duration(data):
    try:
        duration = float(data.get("format", {}).get("duration", 0))
    except (TypeError, ValueError):
        duration = 0
    return duration

def detect_scene_changes(source, threshold=0.25):
    if not capabilities()["ffmpeg"]["available"]:
        raise ValueError("Install FFmpeg and ffprobe first")
    result = run_full([
        "ffmpeg", "-nostdin", "-v", "info", "-i", str(source),
        "-map", "0:v:0", "-vf", f"select='gt(scene,{threshold})',showinfo",
        "-an", "-f", "null", "-"
    ])
    if result.returncode:
        raise ValueError("Scene detection failed: " + result.stderr[-1800:])
    changes = []
    for match in re.finditer(r"pts_time:([0-9]+(?:\.[0-9]+)?)", result.stderr):
        timestamp = round(float(match.group(1)), 3)
        if timestamp > 0 and timestamp not in changes:
            changes.append(timestamp)
    return changes

def detect_silence(source, noise="-35dB", duration=0.5):
    if not capabilities()["ffmpeg"]["available"]:
        raise ValueError("Install FFmpeg and ffprobe first")
    result = run_full([
        "ffmpeg", "-nostdin", "-v", "info", "-i", str(source),
        "-map", "0:a:0", "-af", f"silencedetect=noise={noise}:d={duration}",
        "-f", "null", "-"
    ])
    if result.returncode:
        raise ValueError("Silence detection failed: " + result.stderr[-1800:])
    starts = [float(value) for value in re.findall(r"silence_start:\s*([0-9]+(?:\.[0-9]+)?)", result.stderr)]
    ends = [float(value) for value in re.findall(r"silence_end:\s*([0-9]+(?:\.[0-9]+)?)", result.stderr)]
    intervals = []
    for index, start in enumerate(starts):
        end = ends[index] if index < len(ends) else None
        if end is not None and end > start:
            intervals.append({"start": round(start, 3), "end": round(end, 3), "duration": round(end - start, 3)})
    return intervals

def extract_representative_frames(source, job, duration):
    frames = job / "frames"
    frames.mkdir(parents=True, exist_ok=True)
    candidates = [0.0, duration * 0.25, duration * 0.5, duration * 0.75]
    if duration > 1:
        candidates.append(max(0, duration - 0.5))
    candidates = sorted(set(round(min(max(timestamp, 0), max(duration - 0.001, 0)), 3) for timestamp in candidates))
    paths = []
    for index, timestamp in enumerate(candidates, start=1):
        output = frames / f"frame-{index:02d}-{timestamp:.3f}s.jpg"
        result = run_full([
            "ffmpeg", "-nostdin", "-v", "error", "-n", "-ss", f"{timestamp:.3f}",
            "-i", str(source), "-map", "0:v:0", "-frames:v", "1", "-q:v", "2",
            str(output)
        ])
        if result.returncode:
            raise ValueError("Frame extraction failed: " + result.stderr[-1800:])
        if not output.is_file():
            raise ValueError("Frame extraction did not create " + output.name)
        paths.append({"timestamp": timestamp, "path": str(output)})
    return paths

def timestamped_edit_decisions(duration, scene_changes, silence_intervals, has_audio):
    decisions = []
    if duration > 0:
        decisions.append({
            "source_in": 0.0, "source_out": round(min(duration, 3.0), 3),
            "type": "hook_review", "action": "review",
            "reason": "Inspect the opening for a strong visual hook and immediate context.",
            "confidence": "heuristic", "status": "proposed"
        })
    for timestamp in scene_changes:
        decisions.append({
            "source_in": timestamp, "source_out": timestamp,
            "type": "clean_cut_candidate", "action": "consider_cut",
            "reason": "A measured visual scene change may support a cut or match-cut.",
            "confidence": "measured", "status": "proposed"
        })
    for interval in silence_intervals:
        if interval["duration"] >= 1.0:
            decisions.append({
                "source_in": interval["start"], "source_out": interval["end"],
                "type": "dead_space_review", "action": "consider_trim",
                "reason": "Measured continuous silence may contain dead time; confirm meaning and sound design before trimming.",
                "confidence": "measured", "status": "proposed"
            })
    if has_audio:
        decisions.append({
            "source_in": 0.0, "source_out": round(duration, 3),
            "type": "audio_preservation", "action": "preserve",
            "reason": "Audio is present; preserve the soundtrack and synchronization unless an authorized edit explicitly changes it.",
            "confidence": "measured", "status": "proposed"
        })
    return decisions

def analyze(source, work=None, scene_threshold=0.25):
    if not capabilities()["ffmpeg"]["available"]:
        raise ValueError("Install FFmpeg and ffprobe first")
    if not isinstance(scene_threshold, (int, float)) or isinstance(scene_threshold, bool) or not 0 < scene_threshold <= 1:
        raise ValueError("Scene threshold must be a number greater than 0 and no more than 1")
    source = local_source(source)
    if source.suffix.lower() in IMAGES:
        raise ValueError("V1.2 analyze currently supports video; image analysis is not implemented")
    data = probe(source)
    video = stream(data, "video")
    if video is None:
        raise ValueError("No video stream found")
    duration = media_duration(data)
    if duration <= 0:
        raise ValueError("Video duration could not be determined")
    root = Path(work) if work is not None else ROOT / "work" / "media"
    root.mkdir(parents=True, exist_ok=True)
    job = Path(tempfile.mkdtemp(prefix="analysis-", dir=root))
    source_hash = digest(source)
    report = {
        "schema_version": "1.2",
        "status": "failed",
        "source": str(source),
        "source_hash": source_hash,
        "duration": round(duration, 3),
        "video": {"width": video.get("width"), "height": video.get("height"), "codec": video.get("codec_name")},
        "audio": {"present": bool(stream(data, "audio"))},
        "frames": [],
        "scene_changes": [],
        "silence_intervals": [],
        "speech": {"status": "NOT AVAILABLE", "transcript": None, "limitations": ["No authorized local transcription engine configured"]},
        "editing_decisions": [],
        "limitations": ["Deterministic frame, scene and silence analysis only", "No dialogue understanding or semantic visual assessment", "Representative frames require visual review"],
    }
    try:
        report["frames"] = extract_representative_frames(source, job, duration)
        report["scene_changes"] = detect_scene_changes(source, scene_threshold)
        report["silence_intervals"] = detect_silence(source) if report["audio"]["present"] else []
        report["editing_decisions"] = timestamped_edit_decisions(
            duration, report["scene_changes"], report["silence_intervals"], report["audio"]["present"]
        )
        if digest(source) != source_hash:
            raise ValueError("Source changed during processing")
        report["status"] = "analyzed"
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        report["error"] = str(exc)
        report["status"] = "failed"
        (job / "analysis.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise

    lines = [
        "# Local media analysis",
        f"- Source: `{source}`",
        f"- Duration: {duration:.3f} seconds",
        f"- Dimensions: {video.get('width')}x{video.get('height')}",
        f"- Audio: {'present' if report['audio']['present'] else 'not detected'}",
        f"- Status: {report['status']}",
        "",
        "## Measured evidence",
        f"- Scene changes: {', '.join(f'{value:.3f}s' for value in report['scene_changes']) or 'none detected'}",
        f"- Silence intervals: {len(report['silence_intervals'])} detected",
        "",
        "## Timestamped editing decisions",
    ]
    if not report["editing_decisions"]:
        lines.append("- No editing decisions proposed.")
    for decision in report["editing_decisions"]:
        lines.append(
            f"- {decision['source_in']:.3f}-{decision['source_out']:.3f}s "
            f"**{decision['type']}**: {decision['reason']} "
            f"(`{decision['confidence']}`, `{decision['status']}`)"
        )
    lines.extend([
        "",
        "## Limitations",
        "- Speech transcript and dialogue meaning were not analyzed.",
        "- Scene changes and silence are detector results, not proof of an ideal cut.",
        "- Representative frames are available in `frames/`; visual review is required.",
        "- Source media was not modified.",
    ])
    (job / "analysis.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (job / "analysis.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    report["analysis_json"] = str(job / "analysis.json")
    report["analysis_md"] = str(job / "analysis.md")
    (job / "analysis.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report

def render(source, preset="natural-documentary-v1", aspect="source", work=None):
    if not capabilities()["ffmpeg"]["available"]:
        raise ValueError("Install FFmpeg and ffprobe first")
    source = local_source(source)
    image = source.suffix.lower() in IMAGES
    vf = filters(preset, aspect, image)
    before = probe(source)
    source_hash = digest(source)
    root = Path(work) if work is not None else ROOT / "work" / "media"
    root.mkdir(parents=True, exist_ok=True)
    job = Path(tempfile.mkdtemp(prefix="job-", dir=root))
    output = job / ("enhanced.png" if image else "enhanced.mp4")
    report = {"status": "failed", "preset": preset, "aspect": aspect, "source": str(source),
              "operations": [{"type": "video_filter", "filter": vf}], "visual_qa": "NOT TESTED"}
    try:
        args = ["ffmpeg", "-nostdin", "-v", "error", "-n", "-protocol_whitelist", "file,pipe", "-i", str(source),
                "-map", "0:V:0", "-vf", vf, "-map_metadata", "-1"]
        if image:
            args += ["-frames:v", "1", "-c:v", "png", "-threads", "1"]
        else:
            args += ["-map", "0:a:0?", "-c:v", "libx264", "-crf", "19", "-pix_fmt", "yuv420p",
                     "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
        run(args + [str(output)])
        after = probe(output)
        run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(output), "-map", "0:v:0", "-map", "0:a?", "-f", "null", "-"])
        if digest(source) != source_hash:
            raise ValueError("Source changed during processing")
        if not image and stream(before, "audio") and not stream(after, "audio"):
            raise ValueError("Audio stream missing from output")
        v = stream(after, "video")
        if FORMATS[aspect] and (v["width"], v["height"]) != FORMATS[aspect]:
            raise ValueError("Output dimensions do not match requested aspect")
        report.update(status="rendered", output=str(output), technical_qa="PASS", source_unchanged=True,
                      source_dimensions=[stream(before,"video")["width"], stream(before,"video")["height"]],
                      output_dimensions=[v["width"], v["height"]], source_audio=bool(stream(before,"audio")),
                      output_audio=bool(stream(after,"audio")), limitations=["Visual, speech and music quality require review; first audio track only; no semantic analysis or advanced effects."])
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        report["error"] = str(exc)
        output.unlink(missing_ok=True)
        raise
    finally:
        (job / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor")
    p = sub.add_parser("probe")
    p.add_argument("source")
    p = sub.add_parser("enhance")
    p.add_argument("source")
    p.add_argument("--preset", choices=PRESETS, default="natural-documentary-v1")
    p.add_argument("--aspect", choices=FORMATS, default="source")
    p = sub.add_parser("analyze")
    p.add_argument("source")
    p.add_argument("--scene-threshold", type=float, default=0.25)
    a = parser.parse_args(argv)
    try:
        if a.cmd == "doctor":
            data = capabilities()
        elif a.cmd == "probe":
            data = probe(a.source)
        elif a.cmd == "analyze":
            data = analyze(a.source, scene_threshold=a.scene_threshold)
        else:
            data = render(a.source, a.preset, a.aspect)
        print(json.dumps(data, indent=2))
        return 0
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
