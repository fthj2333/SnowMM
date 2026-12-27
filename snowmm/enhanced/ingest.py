"""Lossless original-material ingestion and conservative installation plans.

Only copied originals are referenced. No installer or script from a package is run.
"""

from __future__ import annotations

import copy
import os
import shutil
import tempfile
import uuid
from pathlib import Path

from ..core.manager import ImportResult
from ..core.models import new_id
from .materials import extract_materials, preview_copy
from .storage import ORIGINALS, RUNTIME_EXTENSIONS, LibraryMod, component, digest, folder_name, inside, linked

ARCHIVES = {".zip", ".7z", ".rar"}
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def runtime(path):
    return Path(path.name.removesuffix(".disabled")).suffix.lower() in RUNTIME_EXTENSIONS


def ordinary_files(source):
    if not source.exists() or linked(source):
        raise ValueError(f"来源不存在或为链接：{source}")
    if source.is_file():
        if runtime(source):
            stem = Path(source.name.removesuffix(".disabled")).stem
            companions = [
                p
                for p in source.parent.iterdir()
                if p.is_file() and runtime(p) and Path(p.name.removesuffix(".disabled")).stem == stem
            ]
            if any(linked(p) for p in companions):
                raise ValueError("配套文件中包含链接")
            return sorted(companions)
        return [source]
    result = []
    for root, dirs, files in os.walk(source, followlinks=False):
        for name in dirs + files:
            if linked(Path(root) / name):
                raise ValueError(f"原始材料含链接，拒绝遗漏或跟随：{name}")
        result.extend(Path(root) / name for name in sorted(files))
    return sorted(result)


def discover(source):
    """A directory with direct payloads is a package, even if it has multiple variants.

    Containers without direct payloads are traversed. Ancestor notes are separate
    retained materials rather than silently discarded or assigned to a random mod.
    """
    if source.is_file() or (source / "mod.json").is_file():
        return [(source, None)]
    all_files = ordinary_files(source)
    if any((runtime(p) or p.suffix.lower() in ARCHIVES) and p.parent == source for p in all_files):
        return [(source, None)]
    found, leftover = [], []
    for child in sorted(source.iterdir()):
        if child.is_dir():
            found.extend(discover(child))
        elif child.is_file():
            leftover.append(child)
    if leftover:
        found.append((source, leftover))
    return found


class OriginalArchive:
    def __init__(self, store):
        self.store = store
        self.pool = {}
        for mod in store.mods:
            for asset in mod.assets:
                self.pool.setdefault((asset["sha256"], asset["size"]), (mod, asset))
            # Legacy pilot payloads stay exactly where they are. Register them as
            # stable assets so new imports can reuse their bytes without moving them.
            for version in mod.versions:
                for info in version["files"]:
                    if "ref" in info:
                        continue
                    path = Path(mod.folder) / "版本" / version["id"] / info["name"]
                    if not path.is_file():
                        continue
                    asset = next((a for a in mod.assets if a["path"] == path.relative_to(mod.folder).as_posix()), None)
                    if asset is None:
                        asset = {
                            "id": "asset_" + uuid.uuid4().hex[:16],
                            "path": path.relative_to(mod.folder).as_posix(),
                            "sha256": info["sha256"],
                            "size": info["size"],
                            "original_name": info["name"],
                        }
                        mod.assets.append(asset)
                    self.pool.setdefault((info["sha256"], info["size"]), (mod, asset))

    def retain(self, mod, source, relative, batch, origin, *, extracted=False):
        """Return both exact source mapping and a deployable candidate if applicable."""
        h, size = digest(source), source.stat().st_size
        candidate = None
        key = (h, size)
        is_runtime = runtime(source)
        if is_runtime and key in self.pool:
            owner, asset = self.pool[key]
            # Do not trust stale metadata when it is about to justify deduplication.
            path = inside(Path(owner.folder), Path(owner.folder) / asset["path"])
            if not path.is_file() or linked(path) or digest(path) != h:
                raise ValueError("去重目标已丢失或被修改，未跳过来源文件")
        else:
            target = inside(Path(mod.folder), Path(mod.folder) / ORIGINALS / component(batch) / relative)
            for part in Path(relative).parts:
                component(part)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                raise FileExistsError(f"原始材料目标重名：{target}")
            shutil.copy2(source, target)
            if digest(target) != h:
                raise OSError("原件复制校验失败")
            owner = mod
            asset = {
                "id": "asset_" + uuid.uuid4().hex[:16],
                "path": target.relative_to(mod.folder).as_posix(),
                "sha256": h,
                "size": size,
                "original_name": source.name,
            }
            if is_runtime:
                mod.assets.append(asset)
                self.pool[key] = (mod, asset)
        record = {"source": origin, "relative": relative, "sha256": h, "size": size, "extracted": extracted}
        if is_runtime:
            ref = {"mod_id": owner.id, "asset_id": asset["id"]}
            record["ref"] = ref
            candidate = {
                "name": component(source.name.removesuffix(".disabled")),
                "sha256": h,
                "size": size,
                "ref": ref.copy(),
                "original_relative": relative,
            }
        else:
            record["path"] = asset["path"]
        mod.source_records.append(record)
        if candidate and not any(
            c["ref"] == candidate["ref"] and c["name"] == candidate["name"] for c in mod.candidates
        ):
            mod.candidates.append(candidate)
        if source.suffix.lower() in IMAGES:
            relative_preview = preview_copy(mod, Path(mod.folder) / asset["path"])
            if relative_preview not in mod.previews:
                mod.previews.append(relative_preview)
            if not mod.cover:
                mod.cover = relative_preview
        return record, candidate

    def ingest(self, mod, sources, *, label="导入", selected=None):
        start = len(mod.candidates)
        original_start = len(mod.source_records)
        batch = component(label + "_" + uuid.uuid4().hex[:8])
        for source in map(Path, sources):
            files = selected if selected is not None else ordinary_files(source)
            for p in files:
                relative = p.relative_to(source).as_posix() if source.is_dir() else p.name
                origin = str(p)
                self.retain(mod, p, relative, batch, origin)
                if p.suffix.lower() in ARCHIVES:
                    with tempfile.TemporaryDirectory(prefix="snowmm-original-") as temp:
                        extract_materials(p, Path(temp))
                        for expanded in sorted(Path(temp).rglob("*")):
                            if expanded.is_file():
                                member = expanded.relative_to(temp).as_posix()
                                self.retain(
                                    mod,
                                    expanded,
                                    "解包/" + p.name + "/" + member,
                                    batch,
                                    str(p) + "#/" + member,
                                    extracted=True,
                                )
        records = mod.source_records[original_start:]
        information = mod.candidates[start:]
        # A repeated import may reuse exactly the same candidate. Include only
        # candidates present in this batch, without adding another payload copy.
        refs = {(r["ref"]["mod_id"], r["ref"]["asset_id"]) for r in records if "ref" in r}
        information = [c for c in mod.candidates if (c["ref"]["mod_id"], c["ref"]["asset_id"]) in refs]
        requirements = []
        manual = [
            r["relative"]
            for r in records
            if Path(r["relative"]).suffix.lower() in {".ini", ".dll", ".exe", ".bat", ".cmd", ".ps1", ".py", ".cfg"}
        ]
        notes = [
            r["relative"]
            for r in records
            if Path(r["relative"]).suffix.lower() in {".txt", ".md"}
            and Path(r["relative"]).name not in {"声明.txt", "00_说明.md"}
        ]
        if manual:
            requirements.append("包含范围外文件，需阅读原件并手工配置：" + "、".join(manual))
        if notes:
            requirements.append("请阅读原包说明并确认安装要求：" + "、".join(notes))
        groups = {(str(Path(c.get("original_relative", c["name"])).parent), Path(c["name"]).stem) for c in information}
        exts = {Path(c["name"]).suffix.lower() for c in information}
        ready = len(groups) == 1 and bool(exts & {".pak", ".utoc"}) and not requirements
        if (".utoc" in exts) != (".ucas" in exts):
            ready = False
            requirements.append("UTOC/UCAS 配套文件不完整，必须补齐后再配置")
        if len(groups) > 1:
            requirements.append("多个运行组的安装关系需要确认；不得默认同时安装所有差分")
        for requirement in requirements:
            if requirement not in mod.requirements:
                mod.requirements.append(requirement)
        return information, ready, batch


def preview_sources(manager, sources):
    result = []
    for source in map(Path, sources):
        for package, selected in discover(source):
            if (package / "mod.json").is_file() and selected is None:
                mod = LibraryMod.read(package)
                result.append(
                    {"source": str(package), "files": mod.original_names, "bytes": mod.size, "state": mod.install_state}
                )
            else:
                files = selected if selected is not None else ordinary_files(package)
                result.append(
                    {
                        "source": str(package),
                        "files": [p.name for p in files],
                        "bytes": sum(p.stat().st_size for p in files),
                        "state": "导入后按文件组与说明判断；多文件关系不明为待配置",
                    }
                )
    return result


def import_sources(
    manager,
    sources,
    *,
    character="杂项",
    skin="default",
    name="",
    author="",
    source_url="",
    note="",
    preview="",
    progress=None,
    category=None,
):
    result = ImportResult()
    category = list(category or manager.category_for(character, skin))
    for part in category:
        component(part)
    archive = OriginalArchive(manager.store)
    for source in map(Path, sources):
        try:
            if source.is_dir() and (
                manager.store.root.resolve().is_relative_to(source.resolve())
                or source.resolve().is_relative_to(manager.store.root.resolve())
            ):
                raise ValueError("不能将资源库自身或其子/上级目录再次导入")
            for package, selected in discover(source):
                if package.is_dir() and (package / "mod.json").is_file() and selected is None:
                    original = LibraryMod.read(package)
                    if manager.store.get_mod(original.id):
                        raise ValueError("同一稳定ID已存在，请使用导入更新版")
                    # External shared assets are not portable as an isolated folder.
                    for info in original.candidates + [f for v in original.versions for f in v["files"]]:
                        if info.get("ref", {}).get("mod_id", original.id) != original.id:
                            raise ValueError("已整理条目引用其他模组，请连同完整资源库迁移")
                    ordinary_files(package)
                    mod = copy.deepcopy(original)
                    destination = manager.store.root.joinpath(*category) / folder_name(mod.name, mod.id)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(package, destination)
                    mod.folder = str(destination)
                    mod.category_parts = category[:]
                else:
                    identity = new_id("mod_")
                    title = name or (package.stem if package.is_file() else package.name)
                    if selected:
                        title += "_来源资料"
                    destination = manager.store.root.joinpath(*category) / folder_name(title, identity)
                    destination.mkdir(parents=True, exist_ok=False)
                    mod = LibraryMod(
                        id=identity,
                        folder=str(destination),
                        name=title,
                        character=character,
                        skin=skin,
                        author=author,
                        source_url=source_url,
                        note=note,
                        category_parts=category[:],
                        provenance=[str(package)],
                    )
                    try:
                        information, ready, batch = archive.ingest(mod, [package], selected=selected)
                        mod.original_names = [r["relative"] for r in mod.source_records if not r["extracted"]]
                        mod.current_version = "v001_安装方案" if ready else "v001_待配置"
                        mod.versions = [
                            {
                                "id": mod.current_version,
                                "label": "原始文件组" if ready else "等待选择组合",
                                "files": information if ready else [],
                                "status": "ready" if ready else "pending",
                                "requirements": mod.requirements[:],
                                "game_versions": "待确认",
                                "tested": "未实测",
                            }
                        ]
                        for sub in (ORIGINALS, "预览", "报告"):
                            (destination / sub).mkdir(exist_ok=True)
                    except BaseException:
                        inside(manager.store.root, destination)
                        shutil.rmtree(destination)
                        # Do not leave pool entries pointing at rolled-back originals.
                        archive = OriginalArchive(manager.store)
                        raise
                manager.store.add_mod(mod)
                mod.save()
                if preview:
                    manager.set_preview(mod, Path(preview))
                result.added.append(mod)
                if category not in manager.store.categories:
                    manager.store.categories.append(category[:])
        except (OSError, ValueError, KeyError, StopIteration) as error:
            result.errors.append(f"{source.name}: {error}")
    if result.added:
        manager.store.save()
    return result


def add_revision(manager, mod, sources, label):
    old = copy.deepcopy({k: v for k, v in mod.__dict__.items() if k != "_registry"})
    archive = OriginalArchive(manager.store)
    batch = None
    originals = Path(mod.folder) / ORIGINALS
    previous_batches = set(originals.iterdir()) if originals.exists() else set()
    try:
        information, ready, batch = archive.ingest(mod, sources, label="更新")
        if not information:
            raise ValueError("没有找到可导入的运行文件")
        revision = f"v{len(mod.versions) + 1:03d}_更新_{uuid.uuid4().hex[:8]}"
        mod.versions.append(
            {
                "id": revision,
                "label": label,
                "files": information if ready else [],
                "requirements": mod.requirements[:] if not ready else [],
                "status": "ready" if ready else "pending",
                "game_versions": "待确认",
                "tested": "未实测",
            }
        )
        mod.provenance.extend(str(p) for p in sources)
        mod.save()
        return revision
    except BaseException:
        mod.__dict__.update(old)
        if originals.exists():
            for target in set(originals.iterdir()) - previous_batches:
                inside(Path(mod.folder), target)
                if linked(target):
                    raise ValueError("回滚目录身份已改变") from None
                shutil.rmtree(target)
        raise


def migrate_originals(mod, backup_root):
    """Explicit maintenance operation only. Scanning never renames anything."""
    folder = Path(mod.folder)
    old, new = folder / "原始压缩包", folder / ORIGINALS
    if not old.exists():
        return False
    if linked(old) or new.exists():
        raise ValueError("原件目录冲突或为链接，迁移已停止")
    backup = backup_root / component(mod.id)
    shutil.copytree(old, backup / "原始压缩包")
    snapshot = copy.deepcopy({k: v for k, v in mod.__dict__.items() if k != "_registry"})
    for name in ("mod.json", "说明.md"):
        if (folder / name).exists():
            shutil.copy2(folder / name, backup / name)

    def replace(value):
        if isinstance(value, str) and value.startswith("原始压缩包/"):
            return ORIGINALS + value[len("原始压缩包") :]
        if isinstance(value, list):
            return [replace(v) for v in value]
        if isinstance(value, dict):
            return {k: replace(v) for k, v in value.items()}
        return value

    try:
        old.rename(new)
        for key, value in snapshot.items():
            setattr(mod, key, replace(value))
        mod.save()
    except BaseException:
        if new.exists() and not old.exists():
            new.rename(old)
        mod.__dict__.update(snapshot)
        for name in ("mod.json", "说明.md"):
            if (backup / name).exists():
                shutil.copy2(backup / name, folder / name)
        raise
    return True
