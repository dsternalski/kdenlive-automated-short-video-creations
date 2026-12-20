import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import uuid
import xml.etree.ElementTree as ET

DEFAULT_CONFIG_FILE = "config.json"
REQUIRED_CONFIG_KEYS = (
    "fps",
    "input_file",
    "output_file",
    "sequences_file",
    "video_resource",
    "sequence_template_name",
    "overlay_template_name",
    "render_sequences",
    "delete_output_project_after_render",
    "render_dir",
    "kdenlive_bin",
    "render_settings",
)
REQUIRED_RENDER_SETTINGS_KEYS = (
    "format",
    "vcodec",
    "crf",
    "preset",
    "acodec",
    "audio_bitrate",
    "pix_fmt",
    "movflags",
    "threads",
)


def load_config(path: str) -> dict:
    if not os.path.isfile(path):
        raise FileNotFoundError(
            f"Config file not found: {os.path.abspath(path)}\n"
            "Copy 'config.example.json' to 'config.json' and update your local paths."
        )
    with open(path, "r", encoding="utf-8") as f:
        config = json.load(f)

    if not isinstance(config, dict):
        raise ValueError(f"'{path}' must contain a JSON object of configuration settings.")

    missing = [key for key in REQUIRED_CONFIG_KEYS if key not in config]
    if missing:
        raise ValueError(
            f"Missing required key(s) in '{path}': {', '.join(missing)}. "
            "See 'config.example.json' for all required fields."
        )

    fps = config["fps"]
    if isinstance(fps, bool) or not isinstance(fps, int) or fps <= 0:
        raise ValueError(f"Config 'fps' must be a positive integer (got {fps!r}).")

    for key in ("render_sequences", "delete_output_project_after_render"):
        if not isinstance(config[key], bool):
            raise ValueError(f"Config '{key}' must be true or false.")

    for key in (
        "input_file",
        "output_file",
        "sequences_file",
        "video_resource",
        "sequence_template_name",
        "overlay_template_name",
        "render_dir",
        "kdenlive_bin",
    ):
        if not isinstance(config[key], str):
            raise ValueError(f"Config '{key}' must be a string.")

    render_settings = config["render_settings"]
    if not isinstance(render_settings, dict):
        raise ValueError("Config 'render_settings' must be a JSON object.")

    missing_render = [
        key for key in REQUIRED_RENDER_SETTINGS_KEYS if key not in render_settings
    ]
    if missing_render:
        raise ValueError(
            f"Missing required key(s) in 'render_settings': {', '.join(missing_render)}. "
            "See 'config.example.json' for all required fields."
        )

    for key in ("crf", "threads"):
        val = render_settings[key]
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise ValueError(f"Config 'render_settings.{key}' must be a non-negative integer.")

    for key in ("format", "vcodec", "preset", "acodec", "audio_bitrate", "pix_fmt", "movflags"):
        if not isinstance(render_settings[key], str) or not render_settings[key].strip():
            raise ValueError(f"Config 'render_settings.{key}' must be a non-empty string.")

    return config


def load_sequences(path: str) -> dict:
    if not os.path.isfile(path):
        raise FileNotFoundError(
            f"Sequences JSON file not found: {os.path.abspath(path)}"
        )
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    if not isinstance(data, dict) or not data:
        raise ValueError(
            f"'{path}' must contain a non-empty JSON object mapping sequence names to settings."
        )

    sequences = {}
    for seq_name, cfg in data.items():
        if not isinstance(cfg, dict):
            raise ValueError(f"Sequence '{seq_name}' must be a JSON object.")

        cuts = cfg.get("cuts")
        if not isinstance(cuts, list) or not cuts:
            raise ValueError(
                f"Sequence '{seq_name}' must have a non-empty 'cuts' list of [start, end] timestamps."
            )

        parsed_cuts = []
        for cut in cuts:
            if (
                not isinstance(cut, list)
                or len(cut) != 2
                or not all(isinstance(ts, str) for ts in cut)
            ):
                raise ValueError(
                    f"Sequence '{seq_name}' has invalid cut {cut!r}; expected [start, end] timestamp strings."
                )
            parsed_cuts.append((cut[0], cut[1]))

        text = cfg.get("text")
        if text is not None and not isinstance(text, str):
            raise ValueError(
                f"Sequence '{seq_name}' 'text' must be a string or null."
            )

        overlay_duration = cfg.get("overlay_duration")
        if overlay_duration is not None and (
            isinstance(overlay_duration, bool)
            or not isinstance(overlay_duration, (int, float))
            or overlay_duration <= 0
        ):
            raise ValueError(
                f"Sequence '{seq_name}' 'overlay_duration' must be a positive number or null."
            )

        sequences[seq_name] = {
            "cuts": parsed_cuts,
            "text": text,
            "overlay_duration": overlay_duration,
        }

    return sequences


def ts_to_frames(ts: str, fps: int) -> int:
    parts = [float(p) for p in ts.strip().split(":")]
    if len(parts) == 3:
        secs = parts[0] * 3600 + parts[1] * 60 + parts[2]
    elif len(parts) == 2:
        secs = parts[0] * 60 + parts[1]
    else:
        secs = parts[0]
    return round(secs * fps)


def frames_to_ts(frames: int, fps: int) -> str:
    frames = max(0, frames)
    total_ms = round((frames / fps) * 1000)
    ms = total_ms % 1000
    total_s = total_ms // 1000
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def frames_to_tc(frames: int, fps: int) -> str:
    frames = max(0, frames)
    f = frames % fps
    total_s = frames // fps
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h:02d}:{m:02d}:{s:02d}:{f:02d}"


def calc_total_frames(cuts: list[tuple[str, str]], fps: int) -> int:
    total = 0
    for start, end in cuts:
        start_f = ts_to_frames(start, fps)
        end_f = ts_to_frames(end, fps)
        if end_f <= start_f:
            raise ValueError(f"End time must be after start time: {start} -> {end}")
        total += (end_f - start_f) + 1
    return total


def resolve_video_path(input_file: str, video_resource: str) -> str:
    path = (
        video_resource
        if os.path.isabs(video_resource)
        else os.path.join(os.path.dirname(os.path.abspath(input_file)), video_resource)
    )
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Video file not found: {path}")
    return path


def get_video_frames(
    video_path: str,
    sequences: dict,
    fps: int,
    kdenlive_bin: str,
) -> int:
    candidates = [
        os.path.join(kdenlive_bin, "ffprobe.exe") if kdenlive_bin else None,
        os.path.join(kdenlive_bin, "ffprobe") if kdenlive_bin else None,
        shutil.which("ffprobe"),
    ]
    ffprobe = next((p for p in candidates if p and os.path.isfile(p)), None)

    if ffprobe:
        output = subprocess.check_output(
            [
                ffprobe,
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                video_path,
            ],
            text=True,
        ).strip()
        return round(float(output) * fps)

    # Fallback if ffprobe isn't available in kdenlive_bin or PATH
    max_end = max(
        ts_to_frames(end, fps)
        for cfg in sequences.values()
        for _, end in cfg["cuts"]
    )
    print("Note: ffprobe not found; setting clip length from your last cut.")
    return max_end + fps


def create_video_chain(
    root: ET.Element,
    video_resource: str,
    video_path: str,
    total_frames: int,
    fps: int,
) -> tuple[ET.Element, str]:
    new_id = next_id(root, "chain")
    new_kid = next_kdenlive_id(root)
    out_ts = frames_to_ts(max(0, total_frames - 1), fps)

    chain = ET.Element("chain", {"id": new_id, "out": out_ts})
    props = {
        "length": str(total_frames),
        "eof": "pause",
        "resource": video_resource.replace("\\", "/"),
        "mlt_service": "avformat",
        "seekable": "1",
        "kdenlive:folderid": "-1",
        "kdenlive:id": new_kid,
        "kdenlive:control_uuid": f"{{{uuid.uuid4()}}}",
        "kdenlive:clip_type": "0",
        "kdenlive:file_size": str(os.path.getsize(video_path)),
    }
    for name, value in props.items():
        set_prop(chain, name, value)

    return chain, out_ts


def get_prop(elem: ET.Element, name: str) -> str | None:
    for prop in elem.findall("property"):
        if prop.get("name") == name:
            return prop.text
    return None


def set_prop(elem: ET.Element, name: str, value: str) -> None:
    for prop in elem.findall("property"):
        if prop.get("name") == name:
            prop.text = value
            return
    prop = ET.SubElement(elem, "property", {"name": name})
    prop.text = value


def next_id(root: ET.Element, prefix: str) -> str:
    pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    highest = -1
    for el in root.iter():
        el_id = el.get("id", "")
        match = pattern.match(el_id)
        if match:
            highest = max(highest, int(match.group(1)))
    return f"{prefix}{highest + 1}"


def next_kdenlive_id(root: ET.Element) -> str:
    highest = 0
    for prop in root.iter("property"):
        if prop.get("name") == "kdenlive:id" and prop.text and prop.text.isdigit():
            highest = max(highest, int(prop.text))
    return str(highest + 1)


def clone_media_chain(base_chain: ET.Element, new_id: str, kind: str) -> ET.Element:
    chain = copy.deepcopy(base_chain)
    chain.set("id", new_id)
    if kind == "audio":
        set_prop(chain, "set.test_audio", "0")
        set_prop(chain, "set.test_image", "1")
    else:
        set_prop(chain, "set.test_audio", "1")
        set_prop(chain, "set.test_image", "0")
    return chain


def clone_title_producer(
    root: ET.Element,
    base_title: ET.Element,
    clip_name: str,
    text: str,
    duration_frames: int,
    fps: int,
) -> tuple[ET.Element, str, str, str]:
    title = copy.deepcopy(base_title)
    new_id = next_id(root, "producer")
    new_kid = next_kdenlive_id(root)
    new_control_uuid = f"{{{uuid.uuid4()}}}"
    new_unique_id = f"{{{uuid.uuid4()}}}"
    out_ts = frames_to_ts(max(0, duration_frames - 1), fps)

    title.set("id", new_id)
    title.set("in", "00:00:00.000")
    title.set("out", out_ts)
    set_prop(title, "length", str(duration_frames))
    set_prop(title, "kdenlive:duration", frames_to_tc(duration_frames, fps))
    set_prop(title, "kdenlive:clipname", clip_name)
    set_prop(title, "kdenlive:id", new_kid)
    set_prop(title, "kdenlive:control_uuid", new_control_uuid)
    set_prop(title, "kdenlive:uniqueId", new_unique_id)
    set_prop(title, "kdenlive:file_hash", hashlib.md5(new_unique_id.encode()).hexdigest())

    xmldata = get_prop(title, "xmldata") or ""
    title_xml = ET.fromstring(xmldata)
    title_xml.set("duration", str(duration_frames))
    title_xml.set("out", str(max(0, duration_frames - 1)))
    content = title_xml.find(".//content")
    if content is not None:
        content.text = text
    set_prop(title, "xmldata", ET.tostring(title_xml, encoding="unicode"))

    return title, new_id, new_kid, out_ts


def get_track_playlists(seq_tractor: ET.Element, elements: dict[str, ET.Element]):
    audio_playlists = []
    video_playlists = []
    for track in seq_tractor.findall("track"):
        track_tractor = elements.get(track.get("producer"))
        if track_tractor is None or track_tractor.tag != "tractor":
            continue
        first_track = track_tractor.find("track")
        if first_track is None:
            continue
        playlist = elements.get(first_track.get("producer"))
        if playlist is None:
            continue
        if get_prop(track_tractor, "kdenlive:audio_track") == "1":
            audio_playlists.append(playlist)
        else:
            video_playlists.append(playlist)
    # In Kdenlive order: audio tracks are [A2, A1], video tracks are [V1, V2]
    return audio_playlists[-1], video_playlists[0], video_playlists[1]


def populate_sequence(
    seq_tractor: ET.Element,
    a1_playlist: ET.Element,
    v1_playlist: ET.Element,
    v2_playlist: ET.Element,
    audio_chain_id: str,
    video_chain_id: str,
    clip_kdenlive_id: str,
    cuts: list[tuple[str, str]],
    overlay: tuple[str, str, str] | None,
    fps: int,
) -> str:
    for pl in (a1_playlist, v1_playlist, v2_playlist):
        for child in list(pl):
            if child.tag in ("entry", "blank"):
                pl.remove(child)

    total_frames = calc_total_frames(cuts, fps)
    for start, end in cuts:
        start_ts = frames_to_ts(ts_to_frames(start, fps), fps)
        end_ts = frames_to_ts(ts_to_frames(end, fps), fps)
        for pl, prod_id in ((a1_playlist, audio_chain_id), (v1_playlist, video_chain_id)):
            entry = ET.SubElement(
                pl, "entry", {"producer": prod_id, "in": start_ts, "out": end_ts}
            )
            prop = ET.SubElement(entry, "property", {"name": "kdenlive:id"})
            prop.text = clip_kdenlive_id

    if overlay is not None:
        title_id, title_kid, title_out_ts = overlay
        entry = ET.SubElement(
            v2_playlist,
            "entry",
            {"producer": title_id, "in": "00:00:00.000", "out": title_out_ts},
        )
        prop = ET.SubElement(entry, "property", {"name": "kdenlive:id"})
        prop.text = title_kid

    out_ts = frames_to_ts(total_frames - 1, fps) if total_frames > 0 else "00:00:00.000"
    seq_tractor.set("out", out_ts)
    set_prop(seq_tractor, "kdenlive:maxduration", str(total_frames))
    set_prop(seq_tractor, "kdenlive:duration", frames_to_ts(total_frames, fps))

    zone_out = str(total_frames)
    set_prop(seq_tractor, "kdenlive:sequenceproperties.zonein", "0")
    set_prop(seq_tractor, "kdenlive:sequenceproperties.zoneout", zone_out)
    set_prop(seq_tractor, "kdenlive:zone_in", "0")
    set_prop(seq_tractor, "kdenlive:zone_out", zone_out)

    return out_ts


def clone_empty_sequence(
    root: ET.Element,
    template_seq: ET.Element,
    elements: dict[str, ET.Element],
    new_name: str,
):
    new_elements = []
    track_id_map = {}

    for track in template_seq.findall("track"):
        old_id = track.get("producer")
        old_tractor = elements.get(old_id)
        if old_tractor is None or old_tractor.tag != "tractor":
            continue  # Keep producer0 (black background)

        cloned_tractor = copy.deepcopy(old_tractor)
        new_tractor_id = next_id(root, "tractor")
        cloned_tractor.set("id", new_tractor_id)
        track_id_map[old_id] = new_tractor_id

        for sub_track in cloned_tractor.findall("track"):
            old_pl = elements[sub_track.get("producer")]
            cloned_pl = copy.deepcopy(old_pl)
            new_pl_id = next_id(root, "playlist")
            cloned_pl.set("id", new_pl_id)
            sub_track.set("producer", new_pl_id)
            elements[new_pl_id] = cloned_pl
            root.append(cloned_pl)
            new_elements.append(cloned_pl)

        for flt in cloned_tractor.findall("filter"):
            flt.set("id", next_id(root, "filter"))

        elements[new_tractor_id] = cloned_tractor
        root.append(cloned_tractor)
        new_elements.append(cloned_tractor)

    new_seq = copy.deepcopy(template_seq)
    new_seq_id = next_id(root, "tractor")
    new_uuid = f"{{{uuid.uuid4()}}}"
    new_seq.set("id", new_seq_id)

    for track in new_seq.findall("track"):
        old_id = track.get("producer")
        if old_id in track_id_map:
            track.set("producer", track_id_map[old_id])

    for trn in new_seq.findall("transition"):
        trn.set("id", next_id(root, "transition"))
    for flt in new_seq.findall("filter"):
        flt.set("id", next_id(root, "filter"))

    set_prop(new_seq, "kdenlive:clipname", new_name)
    set_prop(new_seq, "kdenlive:uuid", new_uuid)
    set_prop(new_seq, "kdenlive:control_uuid", new_uuid)
    set_prop(new_seq, "kdenlive:id", next_kdenlive_id(root))
    set_prop(new_seq, "kdenlive:file_hash", hashlib.md5(new_uuid.encode()).hexdigest())

    elements[new_seq_id] = new_seq
    new_elements.append(new_seq)

    for el in new_elements:
        if el in root:
            root.remove(el)

    return new_seq, new_uuid, new_elements


def render_sequences(
    tree: ET.ElementTree,
    targets: list[tuple[str, str, int]],
    output_dir: str,
    output_file: str,
    kdenlive_bin: str,
    fps: int,
    render_settings: dict,
) -> bool:
    candidates = [
        os.path.join(kdenlive_bin, "melt.exe") if kdenlive_bin else None,
        os.path.join(kdenlive_bin, "melt-7.exe") if kdenlive_bin else None,
        os.path.join(kdenlive_bin, "melt") if kdenlive_bin else None,
        os.path.join(kdenlive_bin, "melt-7") if kdenlive_bin else None,
        shutil.which("melt"),
        shutil.which("melt-7"),
    ]
    melt = next((p for p in candidates if p and os.path.isfile(p)), None)
    if not melt:
        raise FileNotFoundError(
            "melt executable not found. Update 'kdenlive_bin' in your config JSON."
        )

    if not output_dir:
        raise ValueError("Config 'render_dir' must be set when 'render_sequences' is true.")

    output_dir = os.path.abspath(output_dir)
    os.makedirs(output_dir, exist_ok=True)
    work_dir = os.path.dirname(os.path.abspath(output_file))
    temp_mlt = os.path.join(work_dir, "_temp_render.mlt")

    env = os.environ.copy()
    env["PATH"] = os.path.dirname(melt) + os.pathsep + env.get("PATH", "")

    out_format = render_settings["format"].lstrip(".")
    all_ok = True
    try:
        for seq_name, seq_id, total_frames in targets:
            temp_tree = copy.deepcopy(tree)
            temp_root = temp_tree.getroot()
            out_ts = frames_to_ts(max(0, total_frames - 1), fps)

            temp_elements = {el.get("id"): el for el in temp_root if el.get("id")}
            seq_el = temp_elements.get(seq_id)
            if seq_el is not None:
                seq_el.set("in", "00:00:00.000")
                seq_el.set("out", out_ts)
                for track in seq_el.findall("track"):
                    t_el = temp_elements.get(track.get("producer"))
                    if t_el is not None and t_el.tag == "tractor":
                        t_el.set("in", "00:00:00.000")
                        t_el.set("out", out_ts)

            # Update the final projectTractor (MLT reads this tractor's out point)
            proj_tractor = next(
                (t for t in temp_root.findall("tractor") if get_prop(t, "kdenlive:projectTractor") == "1"),
                None,
            )
            if proj_tractor is not None:
                proj_tractor.set("in", "00:00:00.000")
                proj_tractor.set("out", out_ts)
                for trk in proj_tractor.findall("track"):
                    trk.set("producer", seq_id)
                    trk.set("in", "00:00:00.000")
                    trk.set("out", out_ts)
                temp_root.set("producer", proj_tractor.get("id"))
            else:
                temp_root.set("producer", seq_id)

            temp_tree.write(temp_mlt, encoding="utf-8", xml_declaration=True)

            out_video = os.path.join(output_dir, f"{seq_name}.{out_format}").replace("\\", "/")
            last_frame = max(0, total_frames - 1)

            print(f"\nRendering {seq_name} -> {out_video} (frames 0-{last_frame})...")
            subprocess.run(
                [
                    melt,
                    "-progress",
                    "-loglevel", "error",
                    temp_mlt,
                    "in=0",
                    f"out={last_frame}",
                    "-consumer", "avformat",
                    f"target={out_video}",
                    "real_time=-1",
                    "terminate_on_pause=1",
                    f"f={out_format}",
                    f"vcodec={render_settings['vcodec']}",
                    f"crf={render_settings['crf']}",
                    f"preset={render_settings['preset']}",
                    f"acodec={render_settings['acodec']}",
                    f"ab={render_settings['audio_bitrate']}",
                    f"pix_fmt={render_settings['pix_fmt']}",
                    f"movflags={render_settings['movflags']}",
                    f"threads={render_settings['threads']}",
                ],
                stdin=subprocess.DEVNULL,
                cwd=work_dir,
                env=env,
                check=True,
            )

            size = os.path.getsize(out_video) if os.path.exists(out_video) else 0
            if size < 100_000:
                all_ok = False
                print(f"WARNING: {out_video} is tiny ({size / 1024:.1f} KB) — likely only header/1 frame.")
            else:
                print(f"Saved {out_video} ({size / (1024 * 1024):.1f} MB)")
    finally:
        if all_ok and os.path.exists(temp_mlt):
            os.remove(temp_mlt)

    return all_ok


def main():
    parser = argparse.ArgumentParser(
        description="Build Kdenlive short-video sequences and optionally render them."
    )
    parser.add_argument(
        "sequences_file",
        nargs="?",
        help="Optional path to a sequences JSON file (overrides 'sequences_file' in config.json).",
    )
    parser.add_argument(
        "-c",
        "--config",
        default=DEFAULT_CONFIG_FILE,
        help=f"Path to the config JSON file (default: {DEFAULT_CONFIG_FILE}).",
    )
    args = parser.parse_args()

    config = load_config(args.config)
    fps = config["fps"]
    input_file = config["input_file"]
    output_file = config["output_file"]
    video_resource = config["video_resource"]
    sequence_template_name = config["sequence_template_name"]
    overlay_template_name = config["overlay_template_name"]
    should_render = config["render_sequences"]
    delete_output_after_render = config["delete_output_project_after_render"]
    render_dir = config["render_dir"]
    kdenlive_bin = config["kdenlive_bin"]
    render_settings = config["render_settings"]
    sequences_file = args.sequences_file or config["sequences_file"]

    sequences = load_sequences(sequences_file)

    tree = ET.parse(input_file)
    root = tree.getroot()
    project_root = os.path.dirname(os.path.abspath(input_file)).replace("\\", "/")
    root.set("root", project_root)
    elements = {el.get("id"): el for el in root if el.get("id")}

    main_bin = root.find("playlist[@id='main_bin']")
    base_seq = next(
        (t for t in root.findall("tractor") if get_prop(t, "kdenlive:clipname") == sequence_template_name),
        None,
    )
    if base_seq is None:
        raise ValueError(
            f"Sequence template '{sequence_template_name}' not found in '{input_file}'."
        )

    # Use the video if it's already in the Project Bin; otherwise import it
    normalized_res = video_resource.replace("\\", "/")
    base_chain = next(
        (c for c in root.findall("chain") if get_prop(c, "resource") == normalized_res),
        None,
    )
    if base_chain is None:
        video_path = resolve_video_path(input_file, video_resource)
        video_frames = get_video_frames(video_path, sequences, fps, kdenlive_bin)
        base_chain, video_out_ts = create_video_chain(
            root, video_resource, video_path, video_frames, fps
        )
        root.insert(list(root).index(main_bin), base_chain)
        ET.SubElement(
            main_bin,
            "entry",
            {"in": "00:00:00.000", "out": video_out_ts, "producer": base_chain.get("id")},
        )
        print(f"Imported video: {video_resource} ({video_out_ts})")

    base_title = next(
        (p for p in root.findall("producer") if get_prop(p, "kdenlive:clipname") == overlay_template_name),
        None,
    )
    clip_kid = get_prop(base_chain, "kdenlive:id")

    empty_template = copy.deepcopy(base_seq)

    # Insert cloned media chains right before playlist0
    first_pl_idx = list(root).index(root.find("playlist"))
    audio_chain_id = next_id(root, "chain")
    root.insert(first_pl_idx, clone_media_chain(base_chain, audio_chain_id, "audio"))

    video_chain_id = next_id(root, "chain")
    root.insert(first_pl_idx + 1, clone_media_chain(base_chain, video_chain_id, "video"))

    open_seqs = (get_prop(main_bin, "kdenlive:docproperties.opensequences") or "").split(";")
    open_seqs = [u for u in open_seqs if u]
    render_targets = []

    for idx, (seq_name, cfg) in enumerate(sequences.items()):
        cuts = cfg["cuts"]
        text = cfg.get("text")
        total_frames = calc_total_frames(cuts, fps)

        overlay = None
        if text is not None:
            if base_title is None:
                raise ValueError(f"Title template '{overlay_template_name}' not found in Project Bin.")
            dur_sec = cfg.get("overlay_duration")
            overlay_frames = total_frames if dur_sec is None else round(dur_sec * fps)
            title_el, title_id, title_kid, title_out_ts = clone_title_producer(
                root, base_title, f"{overlay_template_name} - {seq_name}", text, overlay_frames, fps
            )
            insert_idx = list(root).index(root.find("playlist"))
            root.insert(insert_idx, title_el)
            ET.SubElement(
                main_bin,
                "entry",
                {"in": "00:00:00.000", "out": title_out_ts, "producer": title_id},
            )
            overlay = (title_id, title_kid, title_out_ts)

        if idx == 0:
            seq_tractor = base_seq
            set_prop(seq_tractor, "kdenlive:clipname", seq_name)
            a1, v1, v2 = get_track_playlists(seq_tractor, elements)
            out_ts = populate_sequence(
                seq_tractor, a1, v1, v2, audio_chain_id, video_chain_id, clip_kid, cuts, overlay, fps
            )
            for entry in main_bin.findall("entry"):
                if entry.get("producer") == seq_tractor.get("id"):
                    entry.set("out", out_ts)
            proj_tractor = next(
                (t for t in root.findall("tractor") if get_prop(t, "kdenlive:projectTractor") == "1"),
                None,
            )
            if proj_tractor is not None:
                proj_tractor.set("out", out_ts)
                for trk in proj_tractor.findall("track"):
                    trk.set("producer", seq_tractor.get("id"))
                    trk.set("out", out_ts)
            render_targets.append((seq_name, seq_tractor.get("id"), total_frames))
        else:
            new_seq, new_uuid, new_elements = clone_empty_sequence(
                root, empty_template, elements, seq_name
            )
            a1, v1, v2 = get_track_playlists(new_seq, elements)
            out_ts = populate_sequence(
                new_seq, a1, v1, v2, audio_chain_id, video_chain_id, clip_kid, cuts, overlay, fps
            )
            bin_idx = list(root).index(main_bin)
            for offset, el in enumerate(new_elements):
                root.insert(bin_idx + offset, el)

            ET.SubElement(
                main_bin,
                "entry",
                {"in": "00:00:00.000", "out": out_ts, "producer": new_seq.get("id")},
            )
            open_seqs.append(new_uuid)
            render_targets.append((seq_name, new_seq.get("id"), total_frames))

    set_prop(main_bin, "kdenlive:docproperties.opensequences", ";".join(open_seqs))

    ET.indent(tree, space=" ")
    tree.write(output_file, encoding="utf-8", xml_declaration=True)
    print(f"Done! Saved {len(sequences)} sequences to {output_file}")

    if should_render:
        all_ok = render_sequences(
            tree, render_targets, render_dir, output_file, kdenlive_bin, fps, render_settings
        )
        if all_ok:
            if (
                delete_output_after_render
                and os.path.exists(output_file)
                and os.path.abspath(output_file) != os.path.abspath(input_file)
            ):
                os.remove(output_file)
                print(f"Removed temporary project file: {output_file}")
            print("All renders complete!")
        else:
            print(f"Some renders had warnings; kept {output_file} for inspection.")


if __name__ == "__main__":
    main()
