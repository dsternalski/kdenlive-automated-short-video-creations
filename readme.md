# Automated Short Video Creation with Kdenlive

Automate turning a single video into multiple short vertical clips (for YouTube Shorts, TikTok, Reels, etc.) using a Kdenlive template project, JSON configuration files, and Kdenlive's `melt` renderer.

The script clones a template sequence in Kdenlive for each clip you define, cuts the source video to your timestamps, adds custom title overlays, saves a new `.kdenlive` project file, and optionally renders every sequence directly to `.mp4`.

## Project Files

| File | Description |
| --- | --- |
| `build_sequences.py` | Main script that builds the Kdenlive project and renders each sequence. You don't need to edit this file for normal use. |
| `config.example.json` | Example template for project and machine-specific settings (committed to Git). |
| `config.json` | Your local configuration with real file paths (listed in `.gitignore` so your personal paths are never committed). |
| `sequences.json` | Defines your clips (cuts, overlay text, and overlay duration). Edit this file for each batch of shorts. |
| `Edits.kdenlive` | Vertical (`720x1080`, 30 fps) Kdenlive template project containing `Sequence 1` and the `Overlay` title clip. |
| `Festive-Cat.mp4` | Example source video (landscape format, rendered into the vertical template). |

## Prerequisites

1. **Kdenlive** — Download and install from [kdenlive.org/download](https://kdenlive.org/download/).
2. **Python 3.10+** — Download and install from [python.org/downloads](https://www.python.org/downloads/). No third-party Python packages are required (standard library only).

## Setup

### 1. Place your source video

Put the video you want to create shorts from into this folder (for example, `Festive-Cat.mp4`), or note its full path.

### 2. Create and edit `config.json`

Copy `config.example.json` to `config.json` (if it doesn't already exist) and open `config.json` in a text editor:

```json
{
  "fps": 30,
  "input_file": "Edits.kdenlive",
  "output_file": "edited.kdenlive",
  "sequences_file": "sequences.json",
  "video_resource": "Festive-Cat.mp4",
  "sequence_template_name": "Sequence 1",
  "overlay_template_name": "Overlay",
  "render_sequences": true,
  "delete_output_project_after_render": true,
  "render_dir": "output/Festive-Cat",
  "kdenlive_bin": "C:/path/to/Kdenlive/bin",
  "render_settings": {
    "format": "mp4",
    "vcodec": "libx264",
    "crf": 20,
    "preset": "medium",
    "acodec": "aac",
    "audio_bitrate": "160k",
    "pix_fmt": "yuv420p",
    "movflags": "+faststart",
    "threads": 0
  }
}
```

> **Windows path tip:** Use forward slashes (`C:/Program Files/kdenlive/bin`) in JSON files—they work on Windows and avoid having to double-escape backslashes (`\\`).

#### Configuration Fields

- **`fps`**: Frame rate of your template project (e.g. `30`).
- **`input_file`**: Your Kdenlive template project filename (e.g. `"Edits.kdenlive"`).
- **`output_file`**: Generated Kdenlive project filename (e.g. `"edited.kdenlive"`).
- **`sequences_file`**: Path to the JSON file defining your clips (e.g. `"sequences.json"`).
- **`video_resource`**: Source video filename (if in the same folder as `input_file`) or full path using forward slashes.
- **`sequence_template_name`**: Name of the starting sequence inside your Kdenlive template project (e.g. `"Sequence 1"`).
- **`overlay_template_name`**: Name of the title clip in your Kdenlive Project Bin (e.g. `"Overlay"`).
- **`render_sequences`**: `true` to automatically render video files, or `false` to only generate `output_file`.
- **`delete_output_project_after_render`**: `true` to delete `output_file` (`edited.kdenlive`) once all renders succeed, or `false` to keep it.
- **`render_dir`**: Output folder for exported videos (created automatically if it does not exist; `output/` is ignored by Git).
- **`kdenlive_bin`**: Path to your Kdenlive `bin` folder containing `melt` (`melt.exe`) and `ffprobe` (`ffprobe.exe`).
- **`render_settings`**: Encoding parameters passed to `melt` (`format`, `vcodec`, `crf`, `preset`, `acodec`, `audio_bitrate`, `pix_fmt`, `movflags`, `threads`). Lower `crf` = higher quality/larger file (18–23 is typical).

#### How to find `kdenlive_bin`

1. Open **Kdenlive**.
2. Go to **Settings → Configure Kdenlive → Environment**.
3. Look at the **Melt path** field and copy everything up to `\bin` (for example, `C:/Program Files/kdenlive/bin`).

## Defining Your Clips (`sequences.json`)

Update `sequences.json` whenever you want to add, remove, or change short clips:

```json
{
  "001": {
    "cuts": [
      ["00:00:03.000", "00:00:13.000"]
    ],
    "text": "Line 1 for clip 001\nLine 2 goes here",
    "overlay_duration": 5.0
  },
  "002": {
    "cuts": [
      ["00:00:00.000", "00:00:07.000"],
      ["00:00:12.000", "00:00:16.500"]
    ],
    "text": "Overlay for clip 002",
    "overlay_duration": null
  },
  "003": {
    "cuts": [
      ["00:00:10.000", "00:00:18.000"]
    ],
    "text": null,
    "overlay_duration": null
  }
}
```

### Field Reference

- **Sequence key** (e.g., `"001"`, `"002"`, `"003"`): The name of the sequence in Kdenlive and the output filename (`001.mp4`, `002.mp4`, etc.). Add as many entries as you want.
- **`cuts`**: A list of `[start, end]` timestamp pairs from the source video.
  - Supported formats: `"HH:MM:SS.mmm"`, `"HH:MM:SS"`, or `"MM:SS"`.
  - Include multiple `[start, end]` pairs in one sequence to splice clips back-to-back.
- **`text`**: Text placed into a cloned copy of the `Overlay` title clip on track V2.
  - Use `\n` for line breaks (e.g., `"This is a\ntest"` renders across two lines).
  - Set to `null` (or omit) if you don't want an overlay on that clip.
- **`overlay_duration`**: How many seconds to display the overlay text from the beginning of the sequence.
  - Set to `null` (or omit) to keep the overlay visible for the entire sequence.

> **JSON syntax reminders:** Use double quotes `"` for keys and strings, `null` (not `None`), `true`/`false` (lowercase), square brackets `[...]` for cuts, and avoid trailing commas after the last item in a list or object.

## Running the Script

1. Open a terminal in this project folder.
   - **Windows shortcut:** Open the folder in File Explorer, click the address bar, type `cmd`, and press **Enter**.
2. Run the script:

   ```bash
   python build_sequences.py
   ```

   Optional flags:

   ```bash
   # Use a different sequences file with your default config.json
   python build_sequences.py path/to/other_sequences.json

   # Use a different config JSON file
   python build_sequences.py --config path/to/other_config.json
   ```

3. When the script finishes:
   - If `"render_sequences": true`, each sequence is rendered as `<sequence_name>.mp4` inside `render_dir` (the `output/` folder is ignored by Git), and the temporary `edited.kdenlive` file is automatically deleted once all renders succeed.
   - If `"render_sequences": false`, `edited.kdenlive` is kept in the project folder so you can open it in Kdenlive and tweak edits manually.

## Notes & Troubleshooting

- **Vertical format:** `Edits.kdenlive` uses a vertical `720x1080` (30 fps) profile. Landscape source videos like `Festive-Cat.mp4` are automatically rendered into that vertical frame.
- **Render settings:** Adjust `"render_settings"` in `config.json` (format, video/audio codecs, `crf`, `preset`, bitrate, threads) without touching the Python script.
- **`Config file not found`:** Copy `config.example.json` to `config.json` and fill in your local paths.
- **`melt executable not found`:** Double-check `"kdenlive_bin"` in `config.json`.
- **`Sequence template '...' not found`:** Make sure `"sequence_template_name"` in `config.json` matches the sequence name in your template `.kdenlive` project.
- **`Title template '...' not found`:** Make sure your template `.kdenlive` project contains a title clip in the Project Bin matching `"overlay_template_name"`.
- **`ffprobe not found`:** The script will still run and estimate source video length from your last cut, or you can point `"kdenlive_bin"` to a Kdenlive `bin` folder containing `ffprobe.exe`.
