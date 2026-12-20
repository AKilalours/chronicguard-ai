"""Turn a page upright, straighten it, and read its words with Tesseract. Shared by both readers.

Upright: Tesseract reads a half-size copy at 0, 90, 180 and 270 degrees and the turn with the most confident words wins.
Its own orientation detection was not used because it needs more text than many referrals have.
Straight: the small angle (up to 3 degrees) at which rows of ink line up best.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from functools import lru_cache

import numpy as np
from PIL import Image, ImageFilter

from .invent import DATA, caching

CACHE = DATA / "cache" / "ocr"                      # only with REFERRALS_CACHE=1; safe to delete; not committed
VERSION = "ocr-2"


class OcrUnavailable(RuntimeError):
    pass


@dataclass
class Word:
    text: str
    conf: float
    x: int
    y: int
    w: int
    h: int
    line: str

    @property
    def right(self):
        return self.x + self.w


@lru_cache(maxsize=1)
def engine() -> tuple[str, str]:
    exe = shutil.which("tesseract")
    if not exe:
        raise OcrUnavailable("Tesseract is not installed. Mac: brew install tesseract; Linux: apt install tesseract-ocr")
    return exe, subprocess.run([exe, "--version"], capture_output=True, text=True).stdout.split("\n")[0]


def tesseract(img: Image.Image, psm: int) -> list[Word]:
    buf = io.BytesIO()
    img.save(buf, "PNG", compress_level=1)
    key = hashlib.sha256(f"{VERSION}|{engine()[1]}|{psm}|".encode() + buf.getvalue()).hexdigest()
    path = CACHE / f"{key}.json"
    if caching() and path.exists():
        return [Word(**w) for w in json.loads(path.read_text())]
    out = subprocess.run([engine()[0], "-", "-", "--psm", str(psm), "--dpi", "200", "tsv"], input=buf.getvalue(),
                         capture_output=True, check=True, env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    words = []
    for r in csv.DictReader(io.StringIO(out.stdout.decode()), delimiter="\t", quoting=csv.QUOTE_NONE):
        if r["text"] and r["text"].strip() and float(r["conf"]) >= 0:
            words.append(Word(r["text"].strip(), float(r["conf"]), int(r["left"]), int(r["top"]), int(r["width"]),
                              int(r["height"]), f"{r['block_num']}.{r['par_num']}.{r['line_num']}"))
    if not caching():
        return words
    CACHE.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps([asdict(w) for w in words]))
    tmp.replace(path)
    return words


def _confidence(img: Image.Image) -> float:
    small = img.resize((img.width * 6 // 10, img.height * 6 // 10), Image.BILINEAR)
    return sum(w.conf for w in tesseract(small, 11) if len(w.text) > 2 and w.text.isalnum() and w.conf > 50)


def upright(img: Image.Image) -> Image.Image:
    turns = [img, img.transpose(Image.ROTATE_90), img.transpose(Image.ROTATE_180), img.transpose(Image.ROTATE_270)]
    with ThreadPoolExecutor(4) as pool:
        scores = list(pool.map(_confidence, turns))
    return turns[int(np.argmax(scores))]


def straighten(img: Image.Image) -> Image.Image:
    small = img.resize((img.width // 3, img.height // 3), Image.BOX)

    def sharp(angle: float) -> float:
        rows = (255 - np.asarray(small.rotate(angle, fillcolor=255), dtype=np.float32)).sum(axis=1)
        return float((np.diff(rows) ** 2).sum())

    best = max(np.arange(-3, 3.01, 0.5), key=sharp)
    best = max(np.arange(best - 0.4, best + 0.41, 0.1), key=sharp)
    return img if abs(best) < 0.15 else img.rotate(float(best), resample=Image.BICUBIC, fillcolor=255)


def without_streaks(img: Image.Image) -> Image.Image:
    """Remove roller streaks: ink columns that run the whole page height.

    Done on the page as received. Streaks are exactly vertical there, and slanted once the page is straightened.
    Ink that continues on both sides of a streak is a letter and is kept.
    """
    a = np.array(img)
    streak = (a < 128).mean(axis=0) > 0.9
    for x in np.flatnonzero(streak):
        lo, hi = x, x
        while lo > 0 and streak[lo]:
            lo -= 1
        while hi < a.shape[1] - 1 and streak[hi]:
            hi += 1
        a[:, x] = np.where((a[:, lo] < 128) & (a[:, hi] < 128), 0, 255)
    return Image.fromarray(a)


def prepare(img: Image.Image) -> Image.Image:
    return straighten(upright(without_streaks(img)))


def read(img: Image.Image) -> list[Word]:
    """Words of a prepared page. Read twice, as laid out and as scattered text; the second adds what the first missed.

    Enlarged before reading: on 80 development packets, values found rose from 82.1% (as scanned, median filter)
    to 86.5% (twice the size, light blur).
    """
    soft = img.filter(ImageFilter.GaussianBlur(1))
    words = _scaled(soft, 2.0, 4)
    extra = [n for n in _scaled(soft, 1.5, 11) if n.conf > 40]
    for n in extra:
        same = [w for w in words if _overlap(n, w)]
        if all(w.conf <= 30 for w in same):             # new, or clearer than what the first reading had there
            words = [w for w in words if w not in same] + [n]
    return [w for w in words if not _speck(w)]


def _speck(w: Word) -> bool:
    """Dust and rule lines that came back as characters."""
    return w.h < 9 or (not any(c.isalnum() for c in w.text) and w.text not in "/-&") or (len(w.text) == 1 and w.conf < 40)


def _scaled(img: Image.Image, k: float, psm: int) -> list[Word]:
    big = img.resize((int(img.width * k), int(img.height * k)), Image.LANCZOS)
    return [Word(w.text, w.conf, round(w.x / k), round(w.y / k), round(w.w / k), round(w.h / k), f"{psm}.{w.line}")
            for w in tesseract(big, psm)]


def _overlap(a: Word, b: Word) -> bool:
    x = min(a.right, b.right) - max(a.x, b.x)
    y = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
    return x > 0.3 * min(a.w, b.w) and y > 0.3 * min(a.h, b.h)
