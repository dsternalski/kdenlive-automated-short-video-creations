import copy
import hashlib
import os
import re
import shutil
import subprocess
import uuid
import xml.etree.ElementTree as ET

FPS = 30
INPUT_FILE = "Edits.kdenlive"   # <-- Your template project filename
OUTPUT_FILE = "edited.kdenlive"  # <-- New file created by this script

# Use just the filename if it's in the same folder as Edits.kdenlive,
# or a full path using forward slashes (e.g. "E:/Game Streaming/Videos/new_video.mp4").
VIDEO_RESOURCE = "Festive-Cat.mp4"
OVERLAY_TEMPLATE_NAME = "Overlay"

RENDER_SEQUENCES = True  # Set to False if you only want to build edited.kdenlive
RENDER_DIR = "<path>/Festive-Cat"
KDENLIVE_BIN = r"<path>/Kdenlive/bin"

# - "cuts": list of (start, end) timestamps ("HH:MM:SS.mmm", "HH:MM:SS", or "MM:SS")
# - "text": overlay text (use \n for a new line, or None for no overlay)
# - "overlay_duration": seconds to show the text (or None to cover the whole sequence)
SEQUENCES = {
    "001": {
        "cuts": [
            ("00:00:03.000", "00:00:13.000"),
        ],
        "text": "Line 1 for clip 001\nLine 2 goes here",
        "overlay_duration": 5.0,
    },
    "002": {
        "cuts": [
            ("00:00:00.000", "00:00:07.000"),
        ],
        "text": "Overlay for clip 002",
        "overlay_duration": None,
    },
     "003": {
        "cuts": [
            ("00:00:10.000", "00:00:18.000"),
        ],
        "text": "Overlay for clip 003",
        "overlay_duration": None,
    },
}


def ts_to_frames(ts: str, fps: int = FPS) -> int:
    parts = [float(p) for p in ts.strip().split(":")]
    if len(parts) == 3:
        secs = parts[0] * 3600 + parts[1] * 60 + parts[2]
    elif len(parts) == 2:
        secs = parts[0] * 60 + parts[1]
    else:
        secs = parts[0]
    return round(secs * fps)


def frames_to_ts(frames: int, fps: int = FPS) -> str:
    frames = max(0, frames)
    total_ms = round((frames / fps) * 1000)
    ms = total_ms % 1000
    total_s = total_ms // 1000
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def frames_to_tc(frames: int, fps: int = FPS) -> str:
    frames = max(0, frames)
    f = frames % fps
    total_s = frames // fps
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h:02d}:{m:02d}:{s:02d}:{f:02d}"


def calc_total_frames(cuts: list[tuple[str, str]]) -> int:
    total = 0
    for start, end in cuts:
        start_f = ts_to_frames(start)
        end_f = ts_to_frames(end)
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


def get_video_frames(video_path: str, sequences: dict, fps: int = FPS) -> int:
    candidates = [
        os.path.join(KDENLIVE_BIN, "ffprobe.exe"),
        shutil.which("ffprobe"),
        r"C:\Program Files\kdenlive\bin\ffprobe.exe",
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

    # Fallback if ffprobe isn't installed in a standard location
    max_end = max(
        ts_to_frames(end, fps)
        for cfg in sequences.values()
        for _, end in cfg["cuts"]
    )
    print("Note: ffprobe not found; setting clip length from your last cut.")
    return max_end + fps


def create_video_chain(
    root: ET.Element, video_resource: str, video_path: str, total_frames: int
) -> tuple[ET.Element, str]:
    new_id = next_id(root, "chain")
    new_kid = next_kdenlive_id(root)
    out_ts = frames_to_ts(max(0, total_frames - 1))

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
) -> tuple[ET.Element, str, str, str]:
    title = copy.deepcopy(base_title)
    new_id = next_id(root, "producer")
    new_kid = next_kdenlive_id(root)
    new_control_uuid = f"{{{uuid.uuid4()}}}"
    new_unique_id = f"{{{uuid.uuid4()}}}"
    out_ts = frames_to_ts(max(0, duration_frames - 1))

    title.set("id", new_id)
    title.set("in", "00:00:00.000")
    title.set("out", out_ts)
    set_prop(title, "length", str(duration_frames))
    set_prop(title, "kdenlive:duration", frames_to_tc(duration_frames))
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
    overlay: tuple[str, str, str] | None = None,
) -> str:
    for pl in (a1_playlist, v1_playlist, v2_playlist):
        for child in list(pl):
            if child.tag in ("entry", "blank"):
                pl.remove(child)

    total_frames = calc_total_frames(cuts)
    for start, end in cuts:
        start_ts = frames_to_ts(ts_to_frames(start))
        end_ts = frames_to_ts(ts_to_frames(end))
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

    out_ts = frames_to_ts(total_frames - 1) if total_frames > 0 else "00:00:00.000"
    seq_tractor.set("out", out_ts)
    set_prop(seq_tractor, "kdenlive:maxduration", str(total_frames))
    set_prop(seq_tractor, "kdenlive:duration", frames_to_ts(total_frames))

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
) -> None:
    candidates = [
        os.path.join(KDENLIVE_BIN, "melt.exe"),
        os.path.join(KDENLIVE_BIN, "melt-7.exe"),
        shutil.which("melt"),
        r"C:\Program Files\kdenlive\bin\melt.exe",
    ]
    melt = next((p for p in candidates if p and os.path.isfile(p)), None)
    if not melt:
        raise FileNotFoundError(
            "melt.exe not found. Update KDENLIVE_BIN at the top of the script."
        )

    os.makedirs(output_dir, exist_ok=True)
    work_dir = os.path.dirname(os.path.abspath(OUTPUT_FILE))
    temp_mlt = os.path.join(work_dir, "_temp_render.mlt")

    env = os.environ.copy()
    env["PATH"] = os.path.dirname(melt) + os.pathsep + env.get("PATH", "")

    all_ok = True
    try:
        for seq_name, seq_id, total_frames in targets:
            temp_tree = copy.deepcopy(tree)
            temp_root = temp_tree.getroot()
            out_ts = frames_to_ts(max(0, total_frames - 1))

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

            out_mp4 = os.path.join(output_dir, f"{seq_name}.mp4").replace("\\", "/")
            last_frame = max(0, total_frames - 1)

            print(f"\nRendering {seq_name} -> {out_mp4} (frames 0-{last_frame})...")
            subprocess.run(
                [
                    melt,
                    "-progress",
                    "-loglevel", "error",
                    temp_mlt,
                    "in=0",
                    f"out={last_frame}",
                    "-consumer", "avformat",
                    f"target={out_mp4}",
                    "real_time=-1",
                    "terminate_on_pause=1",
                    "f=mp4",
                    "vcodec=libx264",
                    "crf=20",          # Lower = higher quality/bigger file (18-23 is typical)
                    "preset=medium",   # faster / medium / slow
                    "acodec=aac",
                    "ab=160k",
                    "pix_fmt=yuv420p",
                    "movflags=+faststart",
                    "threads=0",
                ],
                stdin=subprocess.DEVNULL,
                cwd=work_dir,
                env=env,
                check=True,
            )

            size = os.path.getsize(out_mp4) if os.path.exists(out_mp4) else 0
            if size < 100_000:
                all_ok = False
                print(f"WARNING: {out_mp4} is tiny ({size / 1024:.1f} KB) — likely only header/1 frame.")
            else:
                print(f"Saved {out_mp4} ({size / (1024 * 1024):.1f} MB)")
    finally:
        if all_ok and os.path.exists(temp_mlt):
            os.remove(temp_mlt)


def main():
    tree = ET.parse(INPUT_FILE)
    root = tree.getroot()
    elements = {el.get("id"): el for el in root if el.get("id")}

    main_bin = root.find("playlist[@id='main_bin']")
    base_seq = next(
        t for t in root.findall("tractor") if get_prop(t, "kdenlive:clipname") == "Sequence 1"
    )

    # Use the video if it's already in the Project Bin; otherwise import it
    normalized_res = VIDEO_RESOURCE.replace("\\", "/")
    base_chain = next(
        (c for c in root.findall("chain") if get_prop(c, "resource") == normalized_res),
        None,
    )
    if base_chain is None:
        video_path = resolve_video_path(INPUT_FILE, VIDEO_RESOURCE)
        video_frames = get_video_frames(video_path, SEQUENCES, FPS)
        base_chain, video_out_ts = create_video_chain(
            root, VIDEO_RESOURCE, video_path, video_frames
        )
        root.insert(list(root).index(main_bin), base_chain)
        ET.SubElement(
            main_bin,
            "entry",
            {"in": "00:00:00.000", "out": video_out_ts, "producer": base_chain.get("id")},
        )
        print(f"Imported video: {VIDEO_RESOURCE} ({video_out_ts})")

    base_title = next(
        (p for p in root.findall("producer") if get_prop(p, "kdenlive:clipname") == OVERLAY_TEMPLATE_NAME),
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

    for idx, (seq_name, cfg) in enumerate(SEQUENCES.items()):
        cuts = cfg["cuts"]
        text = cfg.get("text")
        total_frames = calc_total_frames(cuts)

        overlay = None
        if text is not None:
            if base_title is None:
                raise ValueError(f"Title template '{OVERLAY_TEMPLATE_NAME}' not found in Project Bin.")
            dur_sec = cfg.get("overlay_duration")
            overlay_frames = total_frames if dur_sec is None else round(dur_sec * FPS)
            title_el, title_id, title_kid, title_out_ts = clone_title_producer(
                root, base_title, f"Overlay - {seq_name}", text, overlay_frames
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
                seq_tractor, a1, v1, v2, audio_chain_id, video_chain_id, clip_kid, cuts, overlay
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
                new_seq, a1, v1, v2, audio_chain_id, video_chain_id, clip_kid, cuts, overlay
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
    tree.write(OUTPUT_FILE, encoding="utf-8", xml_declaration=True)
    print(f"Done! Saved {len(SEQUENCES)} sequences to {OUTPUT_FILE}")

    if RENDER_SEQUENCES:
        render_sequences(tree, render_targets, RENDER_DIR)
        print("All renders complete!")


if __name__ == "__main__":
    main()
