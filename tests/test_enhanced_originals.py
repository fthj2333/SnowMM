"""Originals, plan references, unresolved installations and portable reconstruction."""

import copy
import json
import shutil
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from snowmm.enhanced.deployment import Deployment
from snowmm.enhanced.ingest import migrate_originals
from snowmm.enhanced.storage import LibraryMod, LibraryStore, digest
from tests import test_enhanced as fixtures


class OriginalTests(unittest.TestCase):
    setUp = fixtures.LibraryTests.setUp
    tearDown = fixtures.LibraryTests.tearDown
    mod = fixtures.LibraryTests.mod

    def package(self, files):
        source = self.root / "原始下载"
        source.mkdir(exist_ok=True)
        for name, value in files.items():
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(value)
        result = self.manager.import_paths([source], category=["杂项"])
        self.assertFalse(result.errors, result.errors)
        return result.added[0]

    def test_loose_originals_notes_preview_retained_without_runtime_copy(self):
        mod = self.package({"中文_100_P.pak": b"pak", "readme.txt": b"install", "preview.png": b"image"})
        self.assertEqual(mod.install_state, "待配置")
        self.assertEqual(len(mod.source_records), 3)
        self.assertTrue(mod.cover.startswith("预览/"))
        self.assertEqual(len(list(Path(mod.folder).rglob("*.pak"))), 1)
        self.assertFalse((Path(mod.folder) / "原始压缩包").exists())

    def test_unknown_multiple_paks_not_split_or_auto_enabled(self):
        mod = self.package({"基础.pak": b"base", "A.pak": b"a", "B.pak": b"b"})
        self.assertEqual(len(self.manager.mods), 1)
        self.assertEqual(mod.install_state, "待配置")
        self.assertTrue(self.manager.set_enabled([mod], True)[1])
        self.manager.running_check = lambda: True
        self.assertTrue(self.manager.set_enabled([mod], True)[1])
        self.assertFalse(self.settings.has_pending)
        with self.assertRaises(ValueError):
            Deployment(self.root / "direct/~SnowMM").apply([mod], "copy")

    def test_two_confirmed_schemes_reference_one_set_of_originals(self):
        mod = self.package({"base.pak": b"base", "A.pak": b"a", "B.pak": b"b"})
        by_name = {f["name"]: f for f in mod.candidates}
        mod.required_files = [by_name["base.pak"]]
        with self.assertRaises(ValueError):
            self.manager.configure_scheme(mod, [by_name["A.pak"]], "missing base", confirmed=True)
        original = {p: digest(p) for p in Path(mod.folder).rglob("*.pak")}
        first = self.manager.configure_scheme(mod, [by_name["base.pak"], by_name["A.pak"]], "A", confirmed=True)
        second = self.manager.configure_scheme(mod, [by_name["base.pak"], by_name["B.pak"]], "B", confirmed=True)
        for revision in [first, second]:
            self.manager.select_version(mod, revision)
            self.assertEqual(self.manager.set_enabled([mod], True), (1, []))
        self.assertEqual({p: digest(p) for p in Path(mod.folder).rglob("*.pak")}, original)
        self.assertTrue((Path(mod.folder) / "版本" / first / "方案.json").exists())

    def test_pending_preset_and_pending_apply_cannot_bypass(self):
        mod = self.package({"one.pak": b"1", "two.pak": b"2"})
        self.store.presets["bad"] = {"ids": [mod.id], "versions": {mod.id: mod.current_version}}
        with self.assertRaises(ValueError):
            self.manager.load_preset("bad")
        self.settings.has_pending = True
        self.settings.pending_ids = [mod.id]
        with self.assertRaises(ValueError):
            self.manager.apply_pending()
        self.assertFalse(self.manager.deployment.enabled_ids())

    def test_dedup_cross_entry_rename_rebuild_and_root_move(self):
        first = self.mod("first.pak", b"shared")
        second = self.mod("different_name.pak", b"shared")
        self.assertEqual(len(list(self.store.root.rglob("*.pak"))), 1)
        self.assertEqual(second.files()[0], first.files()[0])
        self.assertIsNone(self.manager.rename_stem(first, "原件所属条目改名"))
        self.assertEqual(self.manager.set_enabled([second], True), (1, []))
        self.assertTrue((self.manager.deployment.root / "different_name.pak").exists())
        self.assertTrue(self.manager.delete([first])[1])
        self.manager.set_enabled([second], False)
        moved = self.root / "新的中文库"
        shutil.copytree(self.store.root, moved)
        self.store.path.unlink()
        rebuilt = LibraryStore(moved, self.root / "fresh-home").load()
        self.assertFalse(rebuilt.errors)
        restored = rebuilt.get_mod(second.id)
        restored.ensure_deployable()
        self.assertTrue(restored.files()[0].is_relative_to(moved))

    def test_missing_reference_remains_visible_but_cannot_deploy(self):
        mod = self.mod()
        mod.files()[0].unlink()
        self.manager.scan_storage()
        restored = self.store.get_mod(mod.id)
        self.assertIsNotNone(restored)
        self.assertTrue(self.store.errors)
        self.assertTrue(self.manager.set_enabled([restored], True)[1])

    def test_reference_outside_or_nested_reference_rejected(self):
        mod = self.mod()
        info = mod.version()["files"][0]
        for path in ["../outside.pak", "G:/outside.pak", "/outside.pak", "原始模组文件/../../outside.pak"]:
            original = mod.assets[0]["path"]
            mod.assets[0]["path"] = path
            with self.assertRaises(ValueError):
                mod.resolve(info)
            mod.assets[0]["path"] = original
        mod.assets[0]["ref"] = copy.deepcopy(info["ref"])
        with self.assertRaisesRegex(ValueError, "循环"):
            mod.resolve(info)

    def test_archive_multi_variants_retained_once_and_pending(self):
        source = self.root / "多选.zip"
        with zipfile.ZipFile(source, "w") as z:
            z.writestr("A/a.pak", b"a")
            z.writestr("B/a.pak", b"b")
            z.writestr("instructions.txt", b"choose one")
        result = self.manager.import_paths([source], category=["杂项"])
        self.assertFalse(result.errors)
        mod = result.added[0]
        self.assertEqual(mod.install_state, "待配置")
        self.assertEqual(len([p for p in Path(mod.folder).rglob("*.zip") if p.is_file()]), 1)
        self.assertEqual(len(list(Path(mod.folder).rglob("*.pak"))), 2)
        with self.assertRaises(ValueError):
            self.manager.configure_scheme(mod, mod.candidates, "same-name conflict", confirmed=True)

    def test_explicit_co_required_files_atomic_rollback(self):
        mod = self.package({"mesh.pak": b"mesh", "texture.pak": b"texture"})
        rev = self.manager.configure_scheme(mod, mod.candidates, "明确共同安装", confirmed=True)
        self.manager.select_version(mod, rev)
        replace = Path.replace

        def fail(path, target):
            if path.parent.name == "new" and path.name == "texture.pak":
                raise OSError("failure during multi-file deployment")
            return replace(path, target)

        with patch.object(Path, "replace", fail):
            self.assertTrue(self.manager.set_enabled([mod], True)[1])
        self.assertFalse(self.manager.deployment.enabled_ids())
        self.assertEqual(len(list(Path(mod.folder).rglob("*.pak"))), 2)

    def test_manual_requirement_must_be_confirmed(self):
        mod = self.package({"one.pak": b"one", "config.ini": b"not deployed"})
        self.assertEqual(mod.install_state, "待配置")
        with self.assertRaises(ValueError):
            self.manager.configure_scheme(mod, mod.candidates, "unconfirmed")
        rev = self.manager.configure_scheme(mod, mod.candidates, "confirmed", confirmed=True)
        self.manager.select_version(mod, rev)
        self.assertEqual(self.manager.set_enabled([mod], True), (1, []))
        self.assertFalse((self.manager.deployment.root / "config.ini").exists())

    def test_legacy_schema_and_original_folder_migration(self):
        mod = self.mod()
        old = Path(mod.folder) / "原始压缩包"
        (Path(mod.folder) / "原始模组文件").rename(old)
        for asset in mod.assets:
            asset["path"] = asset["path"].replace("原始模组文件/", "原始压缩包/")
        (old / "download.zip").write_bytes(b"raw archive")
        self.assertTrue(migrate_originals(mod, self.root / "backup"))
        self.assertFalse(old.exists())
        self.assertEqual((Path(mod.folder) / "原始模组文件/download.zip").read_bytes(), b"raw archive")
        self.assertTrue((self.root / "backup" / mod.id / "原始压缩包/download.zip").exists())
        # Construct a real schema-1 legacy layout, keeping old version resolution.
        folder = self.root / "legacy"
        (folder / "版本/v001_原始").mkdir(parents=True)
        payload = folder / "版本/v001_原始/old.pak"
        payload.write_bytes(b"legacy")
        raw = {
            "schema": 1,
            "id": "legacy",
            "current_version": "v001_原始",
            "versions": [{"id": "v001_原始", "files": [{"name": "old.pak", "size": 6, "sha256": digest(payload)}]}],
        }
        (folder / "mod.json").write_text(json.dumps(raw), encoding="utf-8")
        legacy = LibraryMod.read(folder)
        legacy.ensure_deployable()
        self.assertEqual(legacy.files(), [payload])

    def test_failed_original_migration_rolls_back(self):
        mod = self.mod()
        old = Path(mod.folder) / "原始压缩包"
        (Path(mod.folder) / "原始模组文件").rename(old)
        for asset in mod.assets:
            asset["path"] = asset["path"].replace("原始模组文件/", "原始压缩包/")
        (old / "x.zip").write_bytes(b"x")
        with patch.object(mod, "save", side_effect=OSError("save failure")), self.assertRaises(OSError):
            migrate_originals(mod, self.root / "backup")
        self.assertTrue(old.exists())
        self.assertFalse((Path(mod.folder) / "原始模组文件").exists())

    def test_companions_selected_via_single_pak_and_missing_pair(self):
        source = self.root / "single"
        source.mkdir()
        for ext in ["pak", "utoc", "ucas", "sig"]:
            (source / ("配套." + ext)).write_bytes(ext.encode())
        result = self.manager.import_paths([source / "配套.pak"], category=["杂项"])
        self.assertEqual(len(result.added[0].files()), 4)
        incomplete = self.root / "incomplete"
        incomplete.mkdir()
        (incomplete / "bad.utoc").write_bytes(b"u")
        result = self.manager.import_paths([incomplete], category=["杂项"])
        self.assertEqual(result.added[0].install_state, "待配置")

    def test_category_container_is_not_one_package_and_notes_not_discarded(self):
        source = self.root / "角色"
        (source / "芬妮/装甲").mkdir(parents=True)
        (source / "肴/装甲").mkdir(parents=True)
        (source / "芬妮/装甲/a.pak").write_bytes(b"a")
        (source / "肴/装甲/b.pak").write_bytes(b"b")
        (source / "collection.txt").write_bytes(b"collection source information")
        result = self.manager.import_paths([source], category=["角色"])
        self.assertFalse(result.errors)
        self.assertEqual(len(result.added), 3)
        self.assertEqual(sum(len(m.source_records) for m in result.added), 3)

    def test_mutated_shared_asset_fails_hash_check(self):
        first = self.mod("one.pak")
        second = self.mod("two.pak")
        first.files()[0].write_bytes(b"changed")
        self.assertTrue(self.manager.set_enabled([second], True)[1])

    def test_missing_revision_reference_rolls_back_current_selection(self):
        mod = self.mod()
        original = mod.current_version
        update = self.root / "new.pak"
        update.write_bytes(b"new")
        revision = self.manager.add_revision(mod, [update])
        mod.files(revision)[0].unlink()
        with self.assertRaisesRegex(ValueError, "缺失"):
            self.manager.select_version(mod, revision)
        self.assertEqual(mod.current_version, original)
        self.assertTrue(mod.files()[0].is_file())
        self.assertEqual(LibraryMod.read(Path(mod.folder)).current_version, original)

    def test_reference_failure_during_directory_move_restores_folder(self):
        mod = self.mod()
        self.store.save()  # Establish the saved layout signature.
        original = Path(mod.folder)
        mod.files()[0].unlink()
        self.assertIsNotNone(self.manager.rename_stem(mod, "不能完成的改名"))
        self.assertEqual(Path(mod.folder), original)
        self.assertTrue(original.is_dir())
        self.assertEqual(LibraryMod.read(original).name, mod.name)
