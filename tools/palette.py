"""Sample a reference frame using Pillow and NumPy. Pass the image and @radix-ui/colors directory."""

import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image

image = Image.open(sys.argv[1]).convert("RGB")
image.thumbnail((420, 420))
pixels = np.asarray(image, dtype=float).reshape(-1, 3)
centers = pixels[np.argsort(pixels.sum(axis=1))[np.linspace(0, len(pixels) - 1, 10, dtype=int)]]
for _ in range(25):
    labels = np.argmin([np.sum((pixels - c) ** 2, axis=1) for c in centers], axis=0)
    for index in range(len(centers)):
        group = pixels[labels == index]
        if len(group):
            centers[index] = group.mean(axis=0)

steps = {}
for sheet in Path(sys.argv[2]).glob("*-dark.css"):
    for name, color in re.findall(r"--([a-z]+-\d+):\s*#([0-9a-f]{6})", sheet.read_text()):
        steps[name] = list(bytes.fromhex(color))

for i in np.argsort(-np.bincount(labels)):
    rgb = centers[i]
    closest = sorted(steps, key=lambda key: np.linalg.norm(rgb - steps[key]))[:2]
    print(bytes(rgb.astype("uint8")).hex(), f"{np.mean(labels == i):.1%}", closest)
