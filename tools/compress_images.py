"""Compress raw PNG/JPG/JPEG/BMP images into WebP (max width 1200px, quality 82).

Usage:
    python tools/compress_images.py <subject> [source_path_or_dir] [--name <clean_name>] [--delete-source]

Examples:
    python tools/compress_images.py surgery
    python tools/compress_images.py surgery inbox_images/table1.png --name surg_q_0001_1 --delete-source
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

SUPPORTED_EXTS = {".png", ".jpg", ".jpeg", ".bmp"}
MAX_WIDTH = 1200
QUALITY = 82


def ensure_pillow():
    try:
        from PIL import Image  # noqa: F401
        return Image
    except ImportError:
        print("Pillow غير مثبتة — جارٍ التثبيت التلقائي...", flush=True)
        subprocess.check_call([sys.executable, "-m", "pip", "install", "Pillow"])
        from PIL import Image
        return Image


def clean_stem(name: str) -> str:
    stem = Path(name).stem.strip()
    stem = re.sub(r"\s+", "_", stem)
    stem = re.sub(r"[^A-Za-z0-9_\-]", "", stem)
    return stem or "img"


def compress_one(Image, src: Path, out_dir: Path, custom_name: str | None = None) -> tuple[Path, int, int]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = clean_stem(custom_name) if custom_name else clean_stem(src.name)
    dst = out_dir / f"{stem}.webp"

    orig_size = src.stat().st_size
    with Image.open(src) as img:
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
        elif img.mode != "RGB":
            img = img.convert("RGB")
        if img.width > MAX_WIDTH:
            ratio = MAX_WIDTH / float(img.width)
            new_size = (MAX_WIDTH, max(1, int(round(img.height * ratio))))
            img = img.resize(new_size, Image.Resampling.LANCZOS)
        img.save(dst, format="WEBP", quality=QUALITY, method=6)

    new_size = dst.stat().st_size
    saved_pct = (1.0 - (new_size / orig_size)) * 100.0 if orig_size > 0 else 0.0
    print(
        f"[OK] {src.name} -> ./{dst.as_posix()} | "
        f"{orig_size / 1024:.1f} KB -> {new_size / 1024:.1f} KB ({saved_pct:.1f}% saved)",
        flush=True,
    )
    return dst, orig_size, new_size


def main():
    parser = argparse.ArgumentParser(description="Convert and compress images to WebP for med12-mcqs.")
    parser.add_argument("subject", help="Subject folder name under images/ (e.g. surgery, ent, endocrine)")
    parser.add_argument("source", nargs="?", default="inbox_images", help="File or directory path (default: inbox_images)")
    parser.add_argument("--name", default=None, help="Clean output filename without extension (single-file mode)")
    parser.add_argument("--delete-source", action="store_true", help="Delete processed raw source file(s)")
    args = parser.parse_args()

    Image = ensure_pillow()
    src_path = Path(args.source)
    out_dir = Path("images") / clean_stem(args.subject)

    if not src_path.exists():
        print(f"[ERR] المسار غير موجود: {src_path}", file=sys.stderr, flush=True)
        sys.exit(1)

    if src_path.is_file():
        files = [src_path] if src_path.suffix.lower() in SUPPORTED_EXTS else []
    else:
        files = sorted(p for p in src_path.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS)

    if not files:
        print(f"لا توجد صور مدعومة (PNG/JPG/JPEG/BMP) في: {src_path}", flush=True)
        return

    total_orig = 0
    total_new = 0
    for f in files:
        _, o_sz, n_sz = compress_one(Image, f, out_dir, args.name if len(files) == 1 else None)
        total_orig += o_sz
        total_new += n_sz
        if args.delete_source:
            try:
                f.unlink()
            except OSError as exc:
                print(f"[WARN] تعذر حذف الملف الخام {f}: {exc}", flush=True)

    saved_total = (1.0 - (total_new / total_orig)) * 100.0 if total_orig > 0 else 0.0
    print(
        f"DONE: {len(files)} file(s) | {total_orig / 1024:.1f} KB -> {total_new / 1024:.1f} KB "
        f"({saved_total:.1f}% total saved)",
        flush=True,
    )


if __name__ == "__main__":
    main()
