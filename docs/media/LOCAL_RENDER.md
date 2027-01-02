# Local render MVP
On macOS install FFmpeg separately (e.g. brew install ffmpeg if you use Homebrew). Review the installed build's license for your intended distribution. No bundled binaries or Python package dependencies.

From the repository root:
```sh
python3 media.py doctor
python3 media.py probe "/path/to/clip.mov"
python3 media.py analyze "/path/to/clip.mov"
python3 media.py enhance "/path/to/clip.mov" --preset midnight-signature-v1 --aspect 9:16
python3 media.py enhance "/path/to/photo.jpg" --preset premium-brand-v1
python3 -m unittest discover -s tests -v
```

The local CLI produces a separate PNG or MP4 and report.json under ignored work/media/job-* directories. It applies conservative contrast/saturation and optional padded aspect conversion, preserves originals, retains first audio track for video, and checks decoding, output dimensions, audio presence and source hash. Audio is re-encoded; visual/audio quality is NOT TESTED. No semantic analysis, trimming, gesture tracking, AI generation, browser upload, or CapCut automation yet. Presets are illustrative deterministic grades, not full creative styles. Local tools may need to be installed before real-media tests run. Do not distribute media or publish without authorization.

The V1.2 analyzer extracts representative JPEG frames and creates a separate `analysis/job-*` directory containing `analysis.json`, `analysis.md`, and `frames/`. It uses FFmpeg for measured scene-change and silence detection and creates timestamped proposed editing decisions. This is evidence extraction and planning, not dialogue understanding or proof of a correct cut. Speech transcripts remain unavailable unless a separate authorized local transcription engine is added.

Use the existing media Markdown prompt for creative analysis and manual handoff. Kling/Descript remain host-dependent; doctor accurately reports no runtime adapters. Next: validated edit-plan execution, frame sampling, browser UI, and authorized provider adapters. 
