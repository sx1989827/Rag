from pymupdf import pymupdf
import re
import unicodedata
from dataclasses import dataclass
from enum import Enum
import hashlib
import json
from pathlib import Path
import re
import unicodedata
from PIL import Image
from source.types import Element
import base64
import io
_RADICALS = "⻅见⻆角⻈讠⻉贝⻋车⻌辶⻐钅⻓长⻔门⻙韦⻚页⻛风⻜飞⻠饣⻢马⻥鱼⻦鸟⻧卤⻨麦⻩黄⻪黾⻬齐⻮齿⻰龙⻳龟⺰纟⻝食⻘青⻣骨⻤鬼⺟母⺠民⺓幺"
_TABLE = {ord(_RADICALS[i]): _RADICALS[i + 1] for i in range(0, len(_RADICALS), 2)}
_TABLE.update({cp: unicodedata.normalize("NFKC", chr(cp)) for cp in range(0x2F00, 0x2FE0)})
_TABLE.update({cp: unicodedata.normalize("NFKC", chr(cp)) for cp in range(0xFB00, 0xFB07)})
_TABLE.update({ord(c): "-" for c in "—–‐−"})
_TABLE.update({ord(c): '"' for c in "“”"})
_TABLE.update({ord(c): "'" for c in "‘’"})
_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")

def normalize_text(s: str) -> str:
    if not s:
        return s
    return "".join(ch for ch in s.translate(_TABLE) if unicodedata.category(ch) != "Cf")


def merge_table(base: str | None, extra: str | None) -> str:
    base = (base or "").strip()
    extra = (extra or "").strip()
    if not base:
        return extra
    if not extra:
        return base

    def rows(text: str) -> list[str]:
        return [l for l in text.splitlines() if l.strip()]

    def cells(line: str) -> list[str]:
        line = line.strip()
        if line.startswith("|"):
            line = line[1:]
        if line.endswith("|"):
            line = line[:-1]
        return [c.strip() for c in line.split("|")]

    def norm(s: str) -> str:
        s = unicodedata.normalize("NFKC", s)
        return re.sub(r"[\s\u00a0\u3000\u00ad]+", "", s).lower()

    base_rows = rows(base)
    extra_rows = rows(extra)

    base_header = cells(base_rows[0]) if len(base_rows) >= 2 and _SEP_RE.match(base_rows[1]) else None

    skip = 0
    if len(extra_rows) >= 2 and _SEP_RE.match(extra_rows[1]):
        if base_header is None:
            skip = 2
        else:
            eh = cells(extra_rows[0])
            if len(eh) == len(base_header):
                a = [norm(c) for c in base_header]
                b = [norm(c) for c in eh]
                same = sum(1 for x, y in zip(a, b) if x == y)
                if same == len(a) or (same >= len(a) - 1 and same / len(a) >= 0.6):
                    skip = 2

    body = [l for l in extra_rows[skip:] if not _SEP_RE.match(l)]
    if not body:
        return base

    return base + "\n" + "\n".join(body)


def same_table_header(t1: str|None , t2: str|None, tolerance: float = 0.6) -> bool:
    def header(text: str|None) -> list[str] | None:
        lines = [l for l in (text or "").strip().splitlines() if l.strip()]
        if len(lines) < 2 or not _SEP_RE.match(lines[1]):
            return None
        line = lines[0].strip()
        if line.startswith("|"):
            line = line[1:]
        if line.endswith("|"):
            line = line[:-1]
        return [c.strip() for c in line.split("|")]

    def norm(s: str) -> str:
        s = unicodedata.normalize("NFKC", s)
        return re.sub(r"[\s\u00a0\u3000\u00ad]+", "", s).lower()

    h1, h2 = header(t1), header(t2)
    if not h1 or not h2 or len(h1) != len(h2):
        return False

    a = [norm(c) for c in h1]
    b = [norm(c) for c in h2]
    if a == b:
        return True
    if tolerance >= 1.0:
        return False

    same = sum(1 for x, y in zip(a, b) if x == y)
    return same >= len(a) - 1 and same / len(a) >= tolerance

def is_toc_or_noise(text: str):
    dots = text.count('...') + text.count('…')
    if dots >= 5:
        return True
    digits_ratio = len(re.findall(r'\d', text)) / max(len(text), 1)
    if digits_ratio > 0.2:
        return True
    return False

def replace_first_remove_rest(
        text: str,
        target: str,
        replacement: str,
) -> str:
    first_index = text.find(target)

    if first_index == -1:
        return text

    before = text[:first_index]
    after = text[first_index + len(target):]
    after = after.replace(target, "")

    return before + replacement + after



def _norm(s: str | None) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    return re.sub(r"\s+", " ", s).strip()

def cache_key(type: str, content:str, title:str) -> str:
    payload = json.dumps(
        [type, content, title],
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()

def generate_file_hash(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def generate_embed_text(item:Element):
    if item["type"] == "table":
        return (item.get("text") or "") + "\n\n" + (item.get("payload") or "")
    else:
        return item.get("text") or ""

def to_rgb_on_white(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    return img.convert("RGB")


def image_hash(rgb: Image.Image) -> str:
    h = hashlib.sha256()
    h.update(f"{rgb.mode}:{rgb.width}x{rgb.height}:".encode())
    h.update(rgb.tobytes())
    return h.hexdigest()

def to_data_url(rgb: Image.Image, max_side: int = 1600) -> str:
    img = rgb.copy()
    img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"

def generate_content_hash(path: str, dpi: int = 50) -> str:
    if Path(path).suffix.lower() == ".txt":
        h = hashlib.sha256()
        h.update(b"txt:utf-8-sig:v1;")
        with open(path, "rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                h.update(block)
        return h.hexdigest()
    h = hashlib.sha256()
    h.update(f"pymupdf={pymupdf.VersionBind};mupdf={pymupdf.version[1]};dpi={dpi};".encode())
    with pymupdf.open(path) as doc:
        h.update(f"pages={doc.page_count};".encode())
        for page in doc:
            pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
            h.update(f"{pix.width}x{pix.height};".encode())
            h.update(pix.samples)
    return h.hexdigest()
