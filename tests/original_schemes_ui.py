"""Exercise the real plan-selection dialog with isolated original materials."""

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["SNOWMM_TEST_NO_HOTKEY"] = "1"
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QLineEdit, QTreeWidget

from snowmm.enhanced.app import create_application


def main():
    output = Path(__file__).resolve().parents[1] / "verification"
    with tempfile.TemporaryDirectory(prefix="snowmm-plan-ui-") as temporary:
        root = Path(temporary)
        home = root / "data"
        home.mkdir()
        (home / "settings.json").write_text(
            json.dumps(
                {
                    "storage_path": str(root / "library"),
                    "deploy_path": str(root / "game/~SnowMM"),
                    "deploy_mode": "copy",
                }
            ),
            encoding="utf-8",
        )
        os.environ["SNOWMM_ENHANCED_HOME"] = str(home)
        app, window = create_application(["plan-ui-test"])
        source = root / "基础与差分"
        source.mkdir()
        for name in ["base.pak", "A.pak", "B.pak"]:
            (source / name).write_bytes(name.encode())
        (source / "安装说明.txt").write_text("基础必装，A与B二选一。", encoding="utf-8")
        result = window.ctx.manager.import_paths([source], category=["角色", "芬妮", "澄意", "原皮"])
        assert not result.errors, result.errors
        mod = result.added[0]
        mod.character = "未归类角色-待确认装甲"
        mod.skin = "不明服装"
        mod.required_files = [next(c for c in mod.candidates if c["name"] == "base.pak")]
        mod.save()
        window.open_library_category([])
        window.resize(1560, 980)
        window.show()
        app.processEvents()
        page = window.library_page
        assert page.character.currentData() == mod.character
        assert page.skin.currentData() == mod.skin
        assert not page.has_unsaved(), "Opening unknown targets must not silently remap them"
        assert "待配置" in page.installation.text()
        snapshots = []

        def select():
            dialog = QApplication.activeModalWidget()
            assert isinstance(dialog, QDialog)
            tree = dialog.findChild(QTreeWidget)
            for i in range(tree.topLevelItemCount()):
                item = tree.topLevelItem(i)
                if item.text(0).startswith("base.pak"):
                    assert item.checkState(0) == Qt.CheckState.Checked
                    assert not item.flags() & Qt.ItemFlag.ItemIsEnabled
                else:
                    assert item.checkState(0) == Qt.CheckState.Unchecked
                if item.text(0).startswith("A.pak"):
                    item.setCheckState(0, Qt.CheckState.Checked)
            dialog.findChild(QCheckBox).setChecked(True)
            dialog.findChild(QLineEdit).setText("基础 + A")
            app.processEvents()
            assert dialog.grab().save(str(output / "安装方案选择.png"))
            dialog.accept()

        QTimer.singleShot(120, select)
        with patch.object(page, "message", side_effect=snapshots.append):
            page.configure_scheme()
        assert len(mod.versions) == 2
        rev = mod.versions[-1]["id"]
        assert {f["name"] for f in mod.version(rev)["files"]} == {"base.pak", "A.pak"}
        assert mod.current_version == "v001_待配置"
        assert not window.ctx.manager.deployment.enabled_ids()
        assert len(list(Path(mod.folder).rglob("*.pak"))) == 3
        page.version.setCurrentIndex(page.version.findData(rev))
        with patch("snowmm.enhanced.workbench.text_dialog") as preview:
            page.preview_scheme()
            assert "SHA-256" in preview.call_args.args[2]
            assert "base.pak" in preview.call_args.args[2]
        with patch("snowmm.enhanced.workbench.shell.reveal") as reveal:
            page.reveal_originals()
            assert reveal.call_args.args[0].name == "原始模组文件"
        app.processEvents()
        assert window.grab().save(str(output / "待配置与原件界面.png"))
        before_close = (Path(mod.folder) / "mod.json").read_bytes()
        window.close()
        assert (Path(mod.folder) / "mod.json").read_bytes() == before_close
        app.quit()
    report = {
        "ok": True,
        "pending_visible": True,
        "required_prechecked_and_locked": True,
        "options_not_preselected": True,
        "explicit_confirmation": True,
        "scheme_preview": True,
        "original_browsing": True,
        "scheme_does_not_switch_or_deploy": True,
    }
    (output / "original-schemes-ui.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
