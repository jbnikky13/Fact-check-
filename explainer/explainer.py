#!/usr/bin/env python3
"""Turn a short script into a captioned, portrait explainer video.

Pipeline:
  plan    script or topic -> scenes.json   (Claude splits it into captioned scenes)
  images  generate missing scene images    (OpenAI image API, optional)
  render  scenes.json -> MP4               (ffmpeg: slow zoom per scene, caption cards, fades)

Requires ffmpeg on PATH, and Pillow + requests (see requirements.txt).
Environment:
  ANTHROPIC_API_KEY   for `plan`
  ANTHROPIC_MODEL     optional, default claude-haiku-5-5
  OPENAI_API_KEY      for `images`, and for `render` when an image is missing
  IMAGE_MODEL         optional, default gpt-image-1
  FONT_PATH           optional path to a .ttf caption font
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 1080, 1920, 30          # 9:16 output
CAPTION_Y = int(H * 0.76)           # caption card sits in the lower third
FADE = 0.35                         # seconds of fade in/out per scene
DEFAULT_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    "/System/Library/Fonts/Supplemental/Georgia.ttf",
    "C:/Windows/Fonts/georgia.ttf",
]


# ---------- helpers ----------

def die(msg):
    sys.exit(f"error: {msg}")


def need_ffmpeg():
    if not shutil.which("ffmpeg"):
        die("ffmpeg not found on PATH")


def load_font(size):
    candidates = [os.environ.get("FONT_PATH")] + DEFAULT_FONT_CANDIDATES
    for path in candidates:
        if path and Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def wrap(text, font, max_width):
    """Greedy word wrap using the font's real measured width."""
    lines, current = [], ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if font.getlength(trial) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return "\n".join(lines)


def caption_card(text, out_path, font_size=56):
    """Render a cream caption label on a transparent canvas, like the caption cards in the reference video."""
    font = load_font(font_size)
    pad_x, pad_y = 32, 20
    body = wrap(text, font, int(W * 0.78) - 2 * pad_x)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    left, top, right, bottom = probe.multiline_textbbox((0, 0), body, font=font, align="center", spacing=10)
    tw, th = int(right - left), int(bottom - top)
    card = Image.new("RGBA", (tw + 2 * pad_x, th + 2 * pad_y), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)
    draw.rounded_rectangle([0, 0, card.width - 1, card.height - 1], radius=6, fill=(244, 236, 216, 245))
    draw.multiline_text((pad_x - left, pad_y - top), body, font=font, fill=(38, 34, 28),
                        align="center", spacing=10)
    card.save(out_path)


def placeholder_image(out_path, index):
    """A flat coloured still for testing the render pipeline without an image API."""
    palette = [(28, 36, 64), (70, 40, 60), (30, 60, 50), (60, 50, 28), (40, 40, 70)]
    Image.new("RGB", (1024, 1536), palette[index % len(palette)]).save(out_path)


def generate_image(prompt, out_path, style=""):
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        die("OPENAI_API_KEY is not set; supply the image or use --placeholder")
    full_prompt = f"{style} {prompt}".strip() + " Portrait orientation. No text, no letters, no captions in the image."
    r = requests.post(
        "https://api.openai.com/v1/images/generations",
        headers={"Authorization": f"Bearer {key}"},
        json={"model": os.environ.get("IMAGE_MODEL", "gpt-image-1"), "prompt": full_prompt,
              "size": "1024x1536", "n": 1},
        timeout=240,
    )
    r.raise_for_status()
    Path(out_path).write_bytes(base64.b64decode(r.json()["data"][0]["b64_json"]))


def load_scenes(path):
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    scenes = data.get("scenes")
    if not scenes:
        die(f"{path} has no scenes")
    for i, s in enumerate(scenes, 1):
        if not s.get("caption"):
            die(f"scene {i} has no caption")
        s.setdefault("duration", 2.5)
    return data, path.parent


# ---------- commands ----------

PLAN_PROMPT = """You are writing a short vertical explainer video (about 45-60 seconds).
Split the material below into scenes. Each scene shows one painted illustration with a short
caption card. Rules:
- Captions are 3-9 words, read aloud at a comfortable pace, and follow the story in order.
- Each scene lasts 2-4 seconds.
- image_prompt describes one illustration for that caption. Keep the characters, setting and
  mood consistent across scenes. Do not ask for text in the image.
- Make at most {n} scenes. Do not invent facts that are not in the material.

Return JSON only, in this shape:
{{"title": string, "style": string, "scenes": [{{"caption": string, "duration": number, "image_prompt": string}}]}}

"style" is one sentence describing the art style shared by every scene.

MATERIAL:
{text}"""


def cmd_plan(args):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        die("ANTHROPIC_API_KEY is not set")
    text = Path(args.input).read_text(encoding="utf-8").strip()
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5"), "max_tokens": 4000,
              "messages": [{"role": "user", "content": PLAN_PROMPT.format(n=args.max_scenes, text=text)}]},
        timeout=180,
    )
    r.raise_for_status()
    raw = "".join(b.get("text", "") for b in r.json().get("content", []))
    match = re.search(r"\{[\s\S]*\}", raw)
    if not match:
        die("model did not return JSON; try again")
    plan = json.loads(match.group(0))
    for i, s in enumerate(plan["scenes"]):
        s["duration"] = min(max(float(s.get("duration", 2.5)), 1.5), 6.0)
        s["image"] = f"art/scene-{i + 1:02d}.png"
    Path(args.output).write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
    total = sum(s["duration"] for s in plan["scenes"])
    print(f"wrote {args.output}: {len(plan['scenes'])} scenes, about {total:.0f}s")


def cmd_images(args):
    data, base = load_scenes(args.scenes)
    (base / "art").mkdir(exist_ok=True)
    for i, s in enumerate(data["scenes"]):
        target = base / s.get("image", f"art/scene-{i + 1:02d}.png")
        s["image"] = str(target.relative_to(base))
        if target.exists() and not args.force:
            continue
        print(f"generating {target.name} ...")
        generate_image(s.get("image_prompt", s["caption"]), target, data.get("style", ""))
    Path(args.scenes).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    print("images done")


def cmd_render(args):
    need_ffmpeg()
    data, base = load_scenes(args.scenes)
    work = Path(args.workdir or base / "build")
    work.mkdir(parents=True, exist_ok=True)
    clips = []

    for i, s in enumerate(data["scenes"]):
        img = base / s.get("image", f"art/scene-{i + 1:02d}.png")
        if not img.exists():
            if args.placeholder:
                img.parent.mkdir(parents=True, exist_ok=True)
                placeholder_image(img, i)
            elif os.environ.get("OPENAI_API_KEY"):
                img.parent.mkdir(parents=True, exist_ok=True)
                generate_image(s.get("image_prompt", s["caption"]), img, data.get("style", ""))
            else:
                die(f"missing image {img}; run `images`, supply it, or pass --placeholder")

        card = work / f"card-{i + 1:02d}.png"
        caption_card(s["caption"], card)

        dur = float(s["duration"])
        frames = max(2, round(dur * FPS))
        clip = work / f"clip-{i + 1:02d}.mp4"
        # Still image -> slow push-in -> caption overlay -> fade in/out.
        fc = (
            f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
            f"zoompan=z='1+0.10*on/{frames}':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":s={W}x{H}:fps={FPS}[z];"
            f"[z][1:v]overlay=x=(W-w)/2:y={CAPTION_Y}:shortest=1,format=yuv420p,"
            f"fade=t=in:st=0:d={FADE},fade=t=out:st={max(dur - FADE, 0):.3f}:d={FADE}[v]"
        )
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-i", str(img),
            "-loop", "1", "-i", str(card),
            "-filter_complex", fc, "-map", "[v]", "-t", f"{dur:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", str(FPS),
            "-an", str(clip),
        ]
        subprocess.run(cmd, check=True)
        clips.append(clip)
        print(f"scene {i + 1}/{len(data['scenes'])} ok")

    listing = work / "clips.txt"
    listing.write_text("".join(f"file '{c.resolve()}'\n" for c in clips), encoding="utf-8")
    silent = work / "silent.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
                    "-c", "copy", str(silent)], check=True)

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    if args.music:
        total = sum(float(s["duration"]) for s in data["scenes"])
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-i", str(silent), "-i", args.music,
            "-filter_complex", f"[1:a]atrim=0:{total:.3f},afade=t=out:st={max(total - 2, 0):.3f}:d=2,volume=0.3[a]",
            "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-shortest", str(out),
        ], check=True)
    else:
        shutil.copy(silent, out)
    print(f"rendered {out}")


def main():
    p = argparse.ArgumentParser(prog="explainer")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("plan", help="split a script or topic into scenes.json")
    sp.add_argument("input", help="text file with the script or topic")
    sp.add_argument("-o", "--output", default="scenes.json")
    sp.add_argument("--max-scenes", type=int, default=18)
    sp.set_defaults(fn=cmd_plan)

    si = sub.add_parser("images", help="generate images for scenes that have none")
    si.add_argument("scenes")
    si.add_argument("--force", action="store_true", help="regenerate existing images")
    si.set_defaults(fn=cmd_images)

    sr = sub.add_parser("render", help="render scenes.json to MP4")
    sr.add_argument("scenes")
    sr.add_argument("-o", "--output", default="explainer.mp4")
    sr.add_argument("--music", help="optional background track (mp3/m4a/wav)")
    sr.add_argument("--workdir", help="where intermediate clips go (default: build/ next to scenes.json)")
    sr.add_argument("--placeholder", action="store_true", help="use flat colour stills for missing images")
    sr.set_defaults(fn=cmd_render)

    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
