"""Make the 300 invented referral packets and the answers for them.

    python -m src.referrals.generate            # writes data/referrals/packets/{dev,heldout}/ and answers
    python -m src.referrals.generate --check    # compare the files on disk with the committed hashes

Same seeds, same files. The committed hashes in data/referrals/manifest.json fix both sets before any reader
exists (docs/decisions.md, 1).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict

import numpy as np
from PIL import Image, ImageFilter

from .invent import DATA, Packet, make, practices
from .layouts import LAYOUTS, SEEN, UNSEEN, cover_page

SEEDS = {"dev": 20261219, "heldout": 91226102}
PACKETS = DATA / "packets"
MANIFEST = DATA / "manifest.json"


def plan(split: str) -> list[Packet]:
    """Contents and look of every packet, without drawing anything."""
    rng = random.Random(SEEDS[split])
    if split == "dev":
        layouts = [n for n in SEEN for _ in range(25)]
    else:
        layouts = [list(SEEN)[n % 8] for n in range(50)] + [list(UNSEEN)[n % 4] for n in range(50)]
    rng.shuffle(layouts)
    out = []
    for n, layout in enumerate(layouts, 1):
        p = make(f"{split}-{n:03d}", layout, practices(split), rng)
        p.look = {"quality": rng.choices(["clean", "fax", "bad"], [35, 45, 20])[0],
                  "turn": rng.choices([0, 90, 180, 270], [86, 5, 5, 4])[0],
                  "skew": round(rng.uniform(-2.5, 2.5), 2) if rng.random() < 0.6 else 0.0,
                  "file": rng.choices(["pdf", "png", "tiff", "jpg"], [60, 15, 10, 15])[0],
                  "cover": rng.random() < 0.2, "seed": rng.randrange(2**31)}
        if p.look["file"] != "pdf":
            p.look["cover"] = False
        out.append(p)
    return out


def worn(img: Image.Image, look: dict) -> Image.Image:
    """Make a clean page look scanned or faxed."""
    r = np.random.default_rng(look["seed"])
    if look["skew"]:
        img = img.rotate(look["skew"], resample=Image.BICUBIC, fillcolor=255)
    if look["turn"]:
        img = img.transpose({90: Image.ROTATE_90, 180: Image.ROTATE_180, 270: Image.ROTATE_270}[look["turn"]])
    if look["quality"] == "clean":
        return img
    bad = look["quality"] == "bad"
    w, h = img.size
    scale = 0.62 if bad else 0.8                        # detail lost by a low-resolution machine
    img = img.resize((int(w * scale), int(h * scale)), Image.BILINEAR).resize((w, h), Image.BILINEAR)
    img = img.filter(ImageFilter.GaussianBlur(1.1 if bad else 0.6))
    a = np.asarray(img).astype(np.float32)
    a += r.normal(0, 26 if bad else 14, a.shape)
    a = np.where(a > (140 if bad else 150), 255, 0).astype(np.uint8)
    for _ in range(900 if bad else 150):                # specks
        y, x, s = int(r.integers(h)), int(r.integers(w)), int(r.integers(1, 4))
        a[y:y + s, x:x + s] = 0 if r.random() < 0.7 else 255
    if bad:
        for _ in range(int(r.integers(1, 4))):          # streaks from a dirty roller
            x = int(r.integers(w))
            a[:, x:x + int(r.integers(1, 4))] = 0
    return Image.fromarray(a).convert("1", dither=Image.NONE)


def draw(p: Packet) -> bytes:
    import io
    rng = random.Random(p.look["seed"])
    pages = [worn(LAYOUTS[p.layout](p, rng).img, p.look)]
    if p.look["cover"]:
        pages.insert(0, worn(cover_page(rng), p.look))
    buf, kind = io.BytesIO(), p.look["file"]
    if kind == "pdf":
        t = time.gmtime(0)                              # no clock in the file: same seed, same bytes
        pages[0].save(buf, "PDF", resolution=200, save_all=True, append_images=pages[1:],
                      creationDate=t, modDate=t)
    elif kind == "jpg":
        pages[0].convert("L").save(buf, "JPEG", quality=60)
    elif kind == "tiff":
        pages[0].convert("1", dither=Image.NONE).save(buf, "TIFF", compression="group4", dpi=(200, 200))
    else:
        pages[0].save(buf, "PNG", optimize=True, dpi=(200, 200))
    return buf.getvalue()


def answer(p: Packet) -> dict:
    row = asdict(p)
    row["file"] = f"{p.packet_id}.{p.look['file']}"
    row["missing"] = sorted(p.missing_how)
    return row


def answers_bytes(split: str) -> bytes:
    return (json.dumps([answer(p) for p in plan(split)], indent=1) + "\n").encode()


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    if ap.parse_args().check:
        want = json.loads(MANIFEST.read_text())
        bad = [n for n, h in want.items() if not (PACKETS / n).exists() or sha((PACKETS / n).read_bytes()) != h]
        print(f"{len(want) - len(bad)} of {len(want)} files match the committed hashes")
        raise SystemExit(1 if bad else 0)
    manifest = {}
    for split in SEEDS:
        (PACKETS / split).mkdir(parents=True, exist_ok=True)
        packets = plan(split)
        with ProcessPoolExecutor(6) as pool:
            for p, data in zip(packets, pool.map(draw, packets, chunksize=8)):
                name = f"{split}/{p.packet_id}.{p.look['file']}"
                (PACKETS / name).write_bytes(data)
                manifest[name] = sha(data)
        data = answers_bytes(split)
        (PACKETS / f"{split}.answers.json").write_bytes(data)
        manifest[f"{split}.answers.json"] = sha(data)
        print(f"{split}: {len(packets)} packets")
    MANIFEST.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
