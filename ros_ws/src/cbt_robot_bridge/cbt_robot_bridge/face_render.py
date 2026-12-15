"""A still picture of the persona's drawn face for one expression, without a browser (Pillow only).

The layers, their places and the drawing order are those of the site (web/img/faces/manifest.json and
web/js/face.js draw()): hair behind, neck, body, head, the eyes (the iris clipped by its mask, the lid shade
multiplied, the lines on top), the brows and the mouth of the expression, the hair in front. The movement
(breathing, bobbing, the swinging hair) is left out: this is the face at rest, for a display node that runs
without a screen (WSL, the server) and for the slides.

Expressions as face.js names them: neutral, attentive, empathic, concerned, thoughtful, warm, thinking;
«attentive» is the neutral face (brows and mouth neutral), «thinking» has its own eyes and brows and the
thoughtful mouth.
"""

from __future__ import annotations

import json
from pathlib import Path

EXPRESSIONS = ("neutral", "attentive", "empathic", "concerned", "thoughtful", "warm", "thinking")
REST_MOUTH = {"attentive": "neutral", "thinking": "thoughtful"}
EYES = {"thinking": "thinking"}
BROWS = {"attentive": "neutral"}


def parts_of(expression: str) -> dict:
    """{brows, eyes, mouth} of an expression, as face.js setExpression does; unknown -> neutral."""
    name = expression if expression in EXPRESSIONS else "neutral"
    return {"brows": BROWS.get(name, name), "eyes": EYES.get(name, "open"), "mouth": REST_MOUTH.get(name, name)}


def layer_order(manifest: dict, expression: str) -> list[str]:
    """The layer keys drawn for an expression at rest, back to front ("Eyes/open" stands for the composed eye)."""
    parts = parts_of(expression)
    order: list[str] = []
    strands = manifest.get("strands")
    if strands:
        if manifest.get("wig"):
            order += ["Hair/back_hidden", "Hair/base_hidden"]
        if manifest.get("hairBack"):
            order.append(manifest["hairBack"]["k"])
    order += ["Base/neck", "Base/body", "Base/head", "Eyes/" + parts["eyes"], "Brows/" + parts["brows"],
              "Mouth/" + parts["mouth"]]
    if strands:
        order.append("Hair/base")
        order += [strand["k"] for strand in strands]
    return [key for key in order if key in manifest["layers"] or key == "Eyes/open"]


def render(faces_dir: Path, avatar: str, expression: str, out_path: Path, width: int = 0) -> Path:
    """Draw one expression of one face (A, M, F) into out_path (PNG). width: scale to this width (0: as drawn)."""
    from PIL import Image, ImageChops

    manifest = json.loads((faces_dir / "manifest.json").read_text(encoding="utf-8"))[avatar]
    layers = manifest["layers"]
    canvas = Image.new("RGBA", (manifest["w"], manifest["h"] - 24), (0, 0, 0, 0))
    cache: dict[str, Image.Image] = {}

    def img(key: str) -> Image.Image | None:
        if key not in layers:
            return None
        if key not in cache:
            cache[key] = Image.open(faces_dir / layers[key]["file"]).convert("RGBA")
        return cache[key]

    def put(key: str) -> None:
        picture = img(key)
        if picture is not None:
            canvas.alpha_composite(picture, (int(layers[key]["x"]), int(layers[key]["y"])))

    for key in layer_order(manifest, expression):
        if key != "Eyes/open":
            put(key)
            continue
        iris, mask = layers.get("Eyes/iris"), layers.get("Eyes/mask")
        if not iris or not mask:
            put("Eyes/open")
            continue
        put("Eyes/no iris")
        # the iris, looking straight ahead, clipped by the mask (canvas «destination-in»)
        clipped = Image.new("RGBA", (mask["w"], mask["h"]), (0, 0, 0, 0))
        clipped.alpha_composite(img("Eyes/iris"), (int(iris["x"] - mask["x"]), int(iris["y"] - mask["y"])))
        alpha = ImageChops.multiply(clipped.getchannel("A"), img("Eyes/mask").getchannel("A"))
        clipped.putalpha(alpha)
        canvas.alpha_composite(clipped, (int(mask["x"]), int(mask["y"])))
        shade = img("Eyes/shade")
        if shade is not None:  # multiply, weighted by the shade's own alpha
            box = (int(layers["Eyes/shade"]["x"]), int(layers["Eyes/shade"]["y"]))
            region = canvas.crop((box[0], box[1], box[0] + shade.width, box[1] + shade.height))
            multiplied = ImageChops.multiply(region.convert("RGB"), shade.convert("RGB")).convert("RGBA")
            multiplied.putalpha(region.getchannel("A"))
            blended = Image.composite(multiplied, region, shade.getchannel("A"))
            canvas.paste(blended, box)
        put("Eyes/lines")

    if width and width != canvas.width:
        canvas = canvas.resize((width, round(canvas.height * width / canvas.width)), Image.LANCZOS)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    background = Image.new("RGBA", canvas.size, (236, 240, 244, 255))  # the session page's light background
    background.alpha_composite(canvas)
    background.convert("RGB").save(out_path, "PNG")
    return out_path
