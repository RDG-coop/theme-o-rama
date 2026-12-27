"""Headless PyQGIS tests for Theme Organizer (QGIS 3.34+ / Qt5 and 4.x / Qt6)."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.PyQt.QtCore import Qt, QObject, pyqtSignal  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication, QComboBox, QMainWindow, QMenu  # noqa: E402
from qgis.core import (  # noqa: E402
    QgsApplication,
    QgsLayoutItemMap,
    QgsPrintLayout,
    QgsProject,
    QgsVectorLayer,
)
from qgis.gui import QgsDockWidget  # noqa: E402

from theme_organizer import layout_links, plugin, theme_model  # noqa: E402
from theme_organizer.qt_compat import qt_enum  # noqa: E402
from theme_organizer.theme_widget import ThemeOrganizerWidget  # noqa: E402

_QGS_APP = None


def _ensure_qgis():
    global _QGS_APP
    if QgsApplication.instance() is None:
        _QGS_APP = QgsApplication([], False)
        _QGS_APP.initQgis()
    return QgsApplication.instance()


class _FakeDesigner(QObject):
    def __init__(self, layout, win: QMainWindow):
        super().__init__(win)
        self._layout = layout
        self._win = win
        self._view_menu = QMenu("&View", win)
        self._panels_menu = self._view_menu.addMenu("&Panels")

    def layout(self):
        return self._layout

    def window(self):
        return self._win

    def viewMenu(self):
        return self._view_menu

    def addDockWidget(self, area, dock):
        self._win.addDockWidget(area, dock)

    def removeDockWidget(self, dock):
        self._win.removeDockWidget(dock)


class _FakeIface(QObject):
    layoutDesignerOpened = pyqtSignal(object)
    layoutDesignerWillBeClosed = pyqtSignal(object)

    def __init__(self, win: QMainWindow):
        super().__init__(win)
        self._win = win
        self._docks = []
        self._designers = []
        self.menu_actions = []
        self.toolbar_actions = []

    def mainWindow(self):
        return self._win

    def addPluginToMenu(self, _name, action):
        self.menu_actions.append(action)

    def removePluginMenu(self, _name, action):
        if action in self.menu_actions:
            self.menu_actions.remove(action)

    def addToolBarIcon(self, action):
        self.toolbar_actions.append(action)

    def removeToolBarIcon(self, action):
        if action in self.toolbar_actions:
            self.toolbar_actions.remove(action)

    def addDockWidget(self, area, dock):
        self._win.addDockWidget(area, dock)
        self._docks.append(dock)

    def removeDockWidget(self, dock):
        self._win.removeDockWidget(dock)
        if dock in self._docks:
            self._docks.remove(dock)

    def openLayoutDesigners(self):
        return list(self._designers)


class ThemeOrganizerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _ensure_qgis()

    def setUp(self):
        self.qp = QgsProject.instance()
        self.qp.clear()

        self.contours = QgsVectorLayer("LineString?crs=EPSG:4326", "Contours", "memory")
        self.plants = QgsVectorLayer("Point?crs=EPSG:4326", "Plants", "memory")
        self.parcels = QgsVectorLayer("Polygon?crs=EPSG:4326", "Parcels", "memory")

        for lyr in (self.contours, self.plants):
            mgr = lyr.styleManager()
            mgr.renameStyle("default", "Ridge Default")
            mgr.addStyleFromLayer("Ridge Overlay")
            mgr.setCurrentStyle("Ridge Default")

        self.qp.addMapLayer(self.contours, False)
        self.qp.addMapLayer(self.plants, False)
        self.qp.addMapLayer(self.parcels, False)

        root = self.qp.layerTreeRoot()
        g_phase = root.addGroup("Phase: Proposed")
        g_phase.addLayer(self.contours)
        g_phase.addLayer(self.plants)
        g_ctx = root.addGroup("Context")
        g_ctx.addLayer(self.parcels)

    def tearDown(self):
        self.qp.clear()
        QApplication.processEvents()

    def test_offline_theme_and_style_editing(self):
        assert theme_model.create_theme_from_canvas("Proposed", self.qp)
        assert theme_model.duplicate_theme("Proposed", "Overlay Mix", self.qp)

        # Edit Overlay Mix offline: hide Plants, switch Contours to 'Ridge Overlay'
        assert theme_model.set_layer_in_theme(
            "Overlay Mix", self.plants.id(), visible=False, project=self.qp
        )
        assert theme_model.set_layer_in_theme(
            "Overlay Mix", self.contours.id(), style_name="Ridge Overlay", project=self.qp
        )

        # Active canvas MUST NOT have changed
        root = self.qp.layerTreeRoot()
        assert root.findLayer(self.plants.id()).itemVisibilityChecked() is True
        assert self.contours.styleManager().currentStyle() == "Ridge Default"

        entries = {e.layer_id: e for e in theme_model.theme_layer_entries("Overlay Mix", self.qp)}
        assert entries[self.plants.id()].visible is False
        assert entries[self.contours.id()].visible is True
        assert entries[self.contours.id()].style_name == "Ridge Overlay"
        assert entries[self.contours.id()].group_path == ("Phase: Proposed",)

        # Blank theme + bulk helpers (invert, bulk_set_style, push_layers_to_themes)
        assert theme_model.create_blank_theme("Empty", self.qp)
        assert theme_model.invert_layers_in_theme("Overlay Mix", [self.plants.id()], self.qp) == 1
        assert theme_model.bulk_set_style(
            "Overlay Mix", [self.contours.id(), self.plants.id(), self.parcels.id()], "Ridge Overlay", project=self.qp
        )
        assert theme_model.push_layers_to_themes("Overlay Mix", ["Empty"], [self.contours.id()], self.qp) == 1
        empty_entries = {e.layer_id: e for e in theme_model.theme_layer_entries("Empty", self.qp)}
        assert empty_entries[self.contours.id()].visible is True
        assert empty_entries[self.contours.id()].style_name == "Ridge Overlay"
        assert empty_entries[self.plants.id()].visible is False

        assert theme_model.rename_theme("Overlay Mix", "Overlay Named", self.qp)
        assert theme_model.apply_theme_to_canvas("Overlay Named", project=self.qp)
        assert root.findLayer(self.plants.id()).itemVisibilityChecked() is True
        assert self.contours.styleManager().currentStyle() == "Ridge Overlay"
        assert theme_model.delete_theme("Empty", self.qp)

    def test_layout_links_and_widget_modes(self):
        assert theme_model.create_theme_from_canvas("Existing", self.qp)
        assert theme_model.create_theme_from_canvas("Proposed", self.qp)

        layout = QgsPrintLayout(self.qp)
        layout.initializeDefaults()
        layout.setName("Sheet 1")
        m1 = QgsLayoutItemMap(layout)
        m1.setId("Map 1")
        layout.addLayoutItem(m1)
        self.qp.layoutManager().addLayout(layout)

        assert layout_links.assign_theme_to_map("Sheet 1", m1.uuid(), "Existing", self.qp)
        bindings = layout_links.layouts_using_theme("Existing", self.qp)
        assert len(bindings) == 1
        assert bindings[0].layout_name == "Sheet 1"

        # Main mode widget + icons + multi-select & bulk editing
        main_w = ThemeOrganizerWidget(mode="main", project=self.qp)
        for btn in (
            main_w.new_btn,
            main_w.dup_btn,
            main_w.rename_btn,
            main_w.del_btn,
            main_w.bulk_invert_btn,
            main_w.visibility_btn,
        ):
            assert not btn.icon().isNull()
        main_w.select_theme("Existing")
        assert main_w.layouts_list.count() == 1
        assert "Sheet 1" in main_w.layouts_list.item(0).text()

        # Visibility filter dropdown at the top filters layers by visible/hidden in theme
        main_w.filter_vis_combo.setCurrentIndex(main_w.filter_vis_combo.findData("hidden"))
        QApplication.processEvents()
        assert main_w.filtered_layer_ids() == []
        main_w.filter_vis_combo.setCurrentIndex(main_w.filter_vis_combo.findData("all"))
        QApplication.processEvents()

        # Find Contours & Plants rows
        checked = qt_enum(Qt, "CheckState", "Checked")
        unchecked = qt_enum(Qt, "CheckState", "Unchecked")
        contours_item = None
        plants_item = None
        phase_grp_item = None
        for i in range(main_w.layer_tree.topLevelItemCount()):
            grp = main_w.layer_tree.topLevelItem(i)
            if grp.text(0) == "Phase: Proposed":
                phase_grp_item = grp
            for j in range(grp.childCount()):
                ch = grp.child(j)
                if ch.text(0) == "Contours":
                    contours_item = ch
                elif ch.text(0) == "Plants":
                    plants_item = ch
        assert phase_grp_item is not None and not phase_grp_item.icon(0).isNull()
        assert contours_item is not None and plants_item is not None
        assert not contours_item.icon(0).isNull()
        assert not plants_item.icon(0).isNull()
        combo = main_w.layer_tree.itemWidget(contours_item, 1)
        assert isinstance(combo, QComboBox)
        combo.setCurrentText("Ridge Overlay")
        QApplication.processEvents()

        entries = {e.layer_id: e for e in theme_model.theme_layer_entries("Existing", self.qp)}
        assert entries[self.contours.id()].style_name == "Ridge Overlay"

        # Multi-select Contours + Plants: hide selected, isolate, invert, bulk set style
        contours_item.setSelected(True)
        plants_item.setSelected(True)
        QApplication.processEvents()
        assert main_w.bulk_sel_label.text() == "2 selected"
        main_w.hide_selected()
        entries = {e.layer_id: e for e in theme_model.theme_layer_entries("Existing", self.qp)}
        assert entries[self.contours.id()].visible is False
        assert entries[self.plants.id()].visible is False
        assert entries[self.parcels.id()].visible is True

        main_w.invert_filtered()
        entries = {e.layer_id: e for e in theme_model.theme_layer_entries("Existing", self.qp)}
        assert entries[self.contours.id()].visible is True
        assert entries[self.plants.id()].visible is True
        assert entries[self.parcels.id()].visible is False

        main_w.bulk_style_combo.setCurrentText("Ridge Default")
        main_w._bulk_apply_style()
        entries = {e.layer_id: e for e in theme_model.theme_layer_entries("Existing", self.qp)}
        assert entries[self.contours.id()].style_name == "Ridge Default"
        assert entries[self.plants.id()].style_name == "Ridge Default"

        # Re-fetch Contours row after bulk rebuilds, clear selection, and test single-row toggle + style re-enable
        main_w.layer_tree.clearSelection()
        QApplication.processEvents()
        contours_item = None
        for i in range(main_w.layer_tree.topLevelItemCount()):
            grp = main_w.layer_tree.topLevelItem(i)
            for j in range(grp.childCount()):
                ch = grp.child(j)
                if ch.text(0) == "Contours":
                    contours_item = ch
        assert contours_item is not None
        combo = main_w.layer_tree.itemWidget(contours_item, 1)
        contours_item.setCheckState(0, unchecked)
        QApplication.processEvents()
        entries = {e.layer_id: e for e in theme_model.theme_layer_entries("Existing", self.qp)}
        assert entries[self.contours.id()].visible is False
        assert self.qp.layerTreeRoot().findLayer(self.contours.id()).itemVisibilityChecked() is True

        # Selecting style on an unchecked row re-enables it cleanly
        combo.setCurrentText("Ridge Overlay")
        QApplication.processEvents()
        assert contours_item.checkState(0) == checked
        entries = {e.layer_id: e for e in theme_model.theme_layer_entries("Existing", self.qp)}
        assert entries[self.contours.id()].visible is True
        assert entries[self.contours.id()].style_name == "Ridge Overlay"

        # Group tri-state toggle turns all child layers in that group off/on in the theme
        main_w.set_all_filtered_visible(True)
        phase_grp = main_w.layer_tree.topLevelItem(0)
        assert phase_grp.text(0) == "Phase: Proposed"
        phase_grp.setCheckState(0, unchecked)
        QApplication.processEvents()
        entries = {e.layer_id: e for e in theme_model.theme_layer_entries("Existing", self.qp)}
        assert entries[self.contours.id()].visible is False
        assert entries[self.plants.id()].visible is False
        assert entries[self.parcels.id()].visible is True

        # Renaming a theme updates layout map-frame references automatically
        assert theme_model.rename_theme("Existing", "Existing v2", self.qp)
        layout_links.rename_theme_in_layouts("Existing", "Existing v2", self.qp)
        assert m1.followVisibilityPresetName() == "Existing v2"
        main_w.reload_all()

        # Layout mode widget: rebinds active map frame and updates theme live
        layout_w = ThemeOrganizerWidget(mode="layout", layout=layout, project=self.qp)
        layout_w.map_combo.setItem(m1)
        layout_w._on_map_combo_changed(m1)
        assert layout_w.active_theme() == "Existing v2"
        idx = layout_w.frame_theme_combo.findData("Proposed")
        layout_w.frame_theme_combo.setCurrentIndex(idx)
        QApplication.processEvents()
        assert m1.followVisibilityPresetName() == "Proposed"

        # Filter hides non-matching layers
        layout_w.filter_edit.setText("Parcels")
        QApplication.processEvents()
        assert layout_w.layer_tree.topLevelItemCount() == 1
        assert layout_w.layer_tree.topLevelItem(0).text(0) == "Context"

        main_w.cleanup()
        layout_w.cleanup()

    def test_plugin_lifecycle_and_designer_docking(self):
        main_win = QMainWindow()
        main_win.show()
        iface = _FakeIface(main_win)

        layout = QgsPrintLayout(self.qp)
        layout.initializeDefaults()
        layout.setName("Permit")
        m1 = QgsLayoutItemMap(layout)
        layout.addLayoutItem(m1)
        self.qp.layoutManager().addLayout(layout)

        des_win = QMainWindow()
        item_dock = QgsDockWidget("Item Properties", des_win)
        item_dock.setObjectName("mItemDock")
        des_win.addDockWidget(qt_enum(Qt, "DockWidgetArea", "RightDockWidgetArea"), item_dock)
        designer = _FakeDesigner(layout, des_win)

        pl = plugin.ThemeOrganizerPlugin(iface)
        pl.initGui()
        assert len(iface.toolbar_actions) == 1
        assert pl._main_dock is not None

        iface.layoutDesignerOpened.emit(designer)
        QApplication.processEvents()
        assert id(designer) in pl._layout_docks
        assert len(designer._panels_menu.actions()) == 1

        # Trigger scheduled reload then unload before timer fires -> must not crash
        pl._main_panel._schedule_reload()
        iface.layoutDesignerWillBeClosed.emit(designer)
        pl.unload()
        QApplication.processEvents()
        assert pl._layout_docks == {}
        assert iface.toolbar_actions == []
        des_win.close()
        main_win.close()


if __name__ == "__main__":
    unittest.main()
