import stat
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from snowmm.enhanced.classification import classify
from snowmm.enhanced.materials import extract_materials, migrate_previews, preview_copy
from tests import test_enhanced as fixtures


class MaterialsTests(unittest.TestCase):
    setUp = fixtures.LibraryTests.setUp
    tearDown = fixtures.LibraryTests.tearDown
    mod = fixtures.LibraryTests.mod

    def archive(self, entries):
        path = self.root / "materials.zip"
        with zipfile.ZipFile(path, "w") as bundle:
            for name, data in entries:
                bundle.writestr(name, data)
        return path

    def test_full_zip_including_notes_and_image_is_retained(self):
        source = self.archive([("mods/a.pak", b"pak"), ("说明.txt", b"notes"), ("sample.png", b"image")])
        result = self.manager.import_paths([source], category=["杂项"])
        self.assertFalse(result.errors)
        mod = result.added[0]
        self.assertEqual(len(mod.source_records), 4)
        self.assertEqual(mod.install_state, "待配置")
        self.assertTrue(mod.cover.startswith("预览/"))
        self.assertTrue(any(p.name == "说明.txt" for p in Path(mod.folder).rglob("*")))
        self.assertTrue(any(p.name == "sample.png" for p in Path(mod.folder).rglob("*")))

    def test_all_paths_checked_before_first_write(self):
        path = self.archive([("a.pak", b"ok"), ("../escape.txt", b"bad")])
        target = self.root / "out"
        with self.assertRaises(ValueError):
            extract_materials(path, target)
        self.assertFalse(target.exists())

    def test_casefold_duplicate_and_file_directory_conflict(self):
        for entries in [[("a.txt", b"1"), ("A.txt", b"2")], [("a", b"file"), ("a/b.txt", b"child")]]:
            path = self.archive(entries)
            with self.assertRaises(ValueError):
                extract_materials(path, self.root / "out")

    def test_link_and_limit_rejected(self):
        path = self.root / "link.zip"
        with zipfile.ZipFile(path, "w") as bundle:
            item = zipfile.ZipInfo("x.txt")
            item.external_attr = (stat.S_IFLNK | 0o777) << 16
            bundle.writestr(item, "target")
        with self.assertRaises(ValueError):
            extract_materials(path, self.root / "out")
        path = self.archive([("x.txt", b"too large")])
        with patch("snowmm.enhanced.materials.MAX_BYTES", 1), self.assertRaises(ValueError):
            extract_materials(path, self.root / "out")

    def test_preview_migration_preserves_order_cover_and_originals(self):
        mod = self.mod()
        originals = Path(mod.folder) / "原始模组文件"
        a, b = originals / "one.png", originals / "two.png"
        a.write_bytes(b"a")
        b.write_bytes(b"b")
        mod.previews = [a.relative_to(mod.folder).as_posix(), b.relative_to(mod.folder).as_posix()]
        mod.cover = mod.previews[1]
        mapping = migrate_previews(mod)
        self.assertEqual(mod.cover, mapping[b.relative_to(mod.folder).as_posix()])
        once = mod.previews[:]
        migrate_previews(mod)
        self.assertEqual(once, mod.previews)
        self.assertEqual(len(list((Path(mod.folder) / "预览").iterdir())), 2)
        self.assertEqual(a.read_bytes(), b"a")
        self.assertEqual(b.read_bytes(), b"b")

    def test_same_image_with_different_name_not_duplicated(self):
        mod = self.mod()
        a, b = self.root / "a.jpg", self.root / "b.png"
        a.write_bytes(b"same")
        b.write_bytes(b"same")
        self.assertEqual(preview_copy(mod, a), preview_copy(mod, b))

    def test_existing_dangling_preview_temporary_is_not_followed(self):
        mod = self.mod()
        image = self.root / "input.png"
        image.write_bytes(b"image")
        with (
            patch("snowmm.enhanced.materials.os.path.lexists", side_effect=lambda p: str(p).endswith(".tmp")),
            self.assertRaisesRegex(ValueError, "临时文件"),
        ):
            preview_copy(mod, image)
        self.assertEqual(list((Path(mod.folder) / "预览").iterdir()), [])

    def test_scene_and_actor_clues_do_not_certify_armor(self):
        self.assertEqual(classify("HSR_Acacia_P.pak")["category"], ["基地", "温泉", "安卡希雅"])
        self.assertEqual(classify("Fenny_base_100_P.pak")["category"], ["基地", "宿舍", "芬妮"])
        clue = classify("FennyC_cos3_100_P.pak")
        self.assertEqual(clue["category"], ["角色", "芬妮", "待确认装甲_C", "待确认服装_cos3"])
        self.assertTrue(classify("HaruB_cos2_module_100_P.pak")["pending_reason"])
        self.assertEqual(classify("unknown.pak")["person"], "待确认对象")
        self.assertEqual(classify("Logistics_Aozora(for HaruB)_P.pak")["category"], ["NPC", "后勤", "待确认对象"])
