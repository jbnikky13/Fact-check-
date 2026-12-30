# story-explainer

Turns a short script or topic into a captioned, portrait (9:16) explainer video in the style of the
illustrated caption videos: one painted image per scene, a cream caption card in the lower third, a slow
push-in on each image, and fades between scenes.

## Pipeline

```
script.txt --plan--> scenes.json --images--> art/*.png --render--> explainer.mp4
```

| Command | What it does | Needs |
|---|---|---|
| `plan` | Claude splits the text into 2-4 second scenes with captions and image prompts | `ANTHROPIC_API_KEY` |
| `images` | Generates an illustration for each scene that has no image yet | `OPENAI_API_KEY` |
| `render` | Builds the MP4 with ffmpeg (optional background music) | `ffmpeg` on PATH |

## Setup

```bash
pip install -r requirements.txt   # Pillow, requests
# ffmpeg must be on PATH
export ANTHROPIC_API_KEY=...      # for plan
export OPENAI_API_KEY=...         # for images (optional if you supply your own art)
```

## Usage

```bash
# 1. Draft scenes from a script
python explainer.py plan my_script.txt -o scenes.json

# 2. Generate art (skips scenes whose image already exists)
python explainer.py images scenes.json

# 3. Render
python explainer.py render scenes.json -o explainer.mp4 --music track.mp3
```

To test the rendering without any API keys:

```bash
python explainer.py render examples/vega-altair.json -o test.mp4 --placeholder
```

`--placeholder` uses flat colour stills for missing images. The sample images are not included in the repo.

## scenes.json

```json
{
  "title": "Short title",
  "style": "Shared art style, applied to every image prompt",
  "scenes": [
    {"caption": "Text on the card", "duration": 2.5, "image": "art/scene-01.png", "image_prompt": "What to draw"}
  ]
}
```

- `caption` wraps automatically. Keep it to 3-9 words per scene.
- `duration` is in seconds. The total length is the sum of the durations.
- `image` can be your own file, such as a painting you made or licensed. If it is missing, `images` generates it from `image_prompt`.

## Notes and limits

- **Art rights.** Use images you made, commissioned or licensed. Don't extract frames from other people's
  videos to use as scenes.
- **Scripts from video.** `plan` works from text. To get a script from an existing video, transcribe its audio
  first (for example with Whisper) and pass the transcript in. On-screen captions can also be read by hand.
- **Quality.** The model drafts scenes. Read the captions and check every fact before publishing.
- **Image generation** uses the OpenAI images endpoint (`gpt-image-1` by default, set `IMAGE_MODEL` to change it).
  Check the current model name and pricing before a large batch.
- **Captions** use DejaVu Serif by default. Set `FONT_PATH` to another `.ttf` file.

## Layout

```
explainer.py            CLI: plan / images / render
examples/vega-altair.json   16-scene sample script
requirements.txt
```
