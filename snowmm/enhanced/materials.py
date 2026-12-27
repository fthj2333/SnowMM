"""Full ZIP material extraction and content-addressed preview copies."""

from __future__ import annotations

import os
import shutil
import stat
import zipfile
from pathlib import Path

from ..core.archives import MAX_BYTES, MAX_FILES, _safe_name
from .storage import digest, inside, linked, relative_file

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def extract_materials(source: Path, target: Path):
    """Validate ALL members before writing any file. Never execute material."""
    if source.suffix.lower() != ".zip":
        from ..core.archives import extract_packages

        return extract_packages(source, target)
    if target.exists() and (linked(target) or any(target.iterdir())):
        raise ValueError("解压目标必须是空的普通目录")
    try:
        with zipfile.ZipFile(source) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_FILES or sum(i.file_size for i in entries) > MAX_BYTES:
                raise ValueError("压缩包超过20000项或8GiB限制")
            names, files = {}, set()
            for info in entries:
                name = _safe_name(info.filename)
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise ValueError("压缩包链接不支持")
                key = name.casefold()
                if key in names:
                    raise ValueError("压缩包存在重名路径")
                names[key] = info
                if not info.is_dir():
                    files.add(key)
                inside(target, target / name)
            for key in names:
                if any(str(p).replace("\\", "/") in files for p in Path(key).parents if str(p) != "."):
                    raise ValueError("压缩包中文件与目录路径冲突")
            for info in entries:
                destination = target / _safe_name(info.filename)
                if info.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                else:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info) as reader, destination.open("xb") as writer:
                        shutil.copyfileobj(reader, writer)
    except (zipfile.BadZipFile, RuntimeError) as error:
        raise ValueError(f"ZIP无法完整解压：{error}") from error


def preview_copy(mod, source: Path) -> str:
    if source.suffix.lower() not in IMAGE_SUFFIXES or not source.is_file() or linked(source):
        raise ValueError("预览来源必须是普通图片文件")
    root = Path(mod.folder)
    folder = inside(root, root / "预览")
    if folder.exists() and linked(folder):
        raise ValueError("预览目录不能是链接")
    folder.mkdir(exist_ok=True)
    checksum = digest(source)
    for existing in sorted(folder.iterdir()):
        if existing.is_file() and not linked(existing) and digest(existing) == checksum:
            return existing.relative_to(root).as_posix()
    destination = folder / (checksum + source.suffix.lower())
    if os.path.lexists(destination):
        raise ValueError("同名预览已被外部修改")
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    if os.path.lexists(temporary):
        raise ValueError("预览临时文件已存在，请先检查")
    try:
        with source.open("rb") as reader, temporary.open("xb") as writer:
            shutil.copyfileobj(reader, writer)
        if digest(temporary) != checksum:
            raise OSError("预览复制校验失败")
        temporary.rename(destination)
    finally:
        if temporary.exists() and not linked(temporary):
            temporary.unlink()
    return destination.relative_to(root).as_posix()


def migrate_previews(mod):
    """Keep original images, cover choice and order. Repeated runs are no-ops."""
    original = mod.previews[:]
    cover = mod.cover
    mapping = {p: preview_copy(mod, relative_file(Path(mod.folder), p)) for p in original}
    if cover and cover not in mapping:
        mapping[cover] = preview_copy(mod, relative_file(Path(mod.folder), cover))
    mod.previews = list(dict.fromkeys(mapping[p] for p in original))
    mod.cover = mapping.get(cover, cover)
    return mapping
