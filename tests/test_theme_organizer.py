"""Headless PyQGIS tests for Theme Organizer (QGIS 3.34+ / Qt5 and 4.x / Qt6)."""

from __future__ import annotations

import atexit
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import (  # noqa: E402
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsLayoutItemMap,
    QgsLineSymbol,
    QgsMarkerSymbol,
    QgsPrintLayout,
    QgsProject,
    QgsRasterLayer,
    QgsRasterSingleColorRenderer,
    QgsRendererCategory,
    QgsSingleSymbolRenderer,
    QgsVectorLayer,
)
from qgis.gui import QgsDockWidget  # noqa: E402
from qgis.PyQt.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QObject, QPoint, QPointF, QSize, Qt, pyqtSignal  # noqa: E402
from qgis.PyQt.QtGui import QColor, QMouseEvent, QWheelEvent  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication, QComboBox, QMainWindow, QMenu, QPushButton, QToolButton  # noqa: E402

from theme_organizer import layout_links, plugin, style_icons, theme_model, theme_widget  # noqa: E402
from theme_organizer.qt_compat import qt_enum  # noqa: E402
from theme_organizer.theme_widget import ThemeOrganizerWidget  # noqa: E402

_QGS_APP = None


def _shutdown_qgis():
    if _QGS_APP is not None:
        _QGS_APP.processEvents()
        _QGS_APP.exitQgis()


def _ensure_qgis():
    global _QGS_APP
    if QgsApplication.instance() is None:
        _QGS_APP = QgsApplication([], False)
        _QGS_APP.initQgis()
        atexit.register(_shutdown_qgis)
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
        self.shown_properties = []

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

    def showLayerProperties(self, layer, page=""):
        mgr = layer.styleManager() if layer is not None and hasattr(layer, "styleManager") else None
        cur = mgr.currentStyle() if mgr is not None else ""
        self.shown_properties.append((layer, page, cur))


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

        # Give Contours distinct symbology between Ridge Default and Ridge Overlay
        cmgr = self.contours.styleManager()
        cmgr.setCurrentStyle("Ridge Default")
        self.contours.setRenderer(
            QgsSingleSymbolRenderer(QgsLineSymbol.createSimple({"color": "139,69,19", "width": "0.6"}))
        )
        cmgr.setCurrentStyle("Ridge Overlay")
        self.contours.setRenderer(
            QgsSingleSymbolRenderer(
                QgsLineSymbol.createSimple({"color": "120,120,120", "width": "0.3", "line_style": "dash"})
            )
        )
        self.contours.setOpacity(0.45)
        cmgr.setCurrentStyle("Ridge Default")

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
        assert theme_model.set_layer_in_theme("Overlay Mix", self.plants.id(), visible=False, project=self.qp)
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

        # Add Named Style offline (never mutates currentStyle on canvas) & Layer Properties shortcut
        added = theme_model.add_named_style_to_layers(
            [self.contours.id(), self.plants.id()],
            "Muted Overlay",
            source_by_lid={self.contours.id(): "Ridge Overlay"},
            project=self.qp,
        )
        assert set(added) == {self.contours.id(), self.plants.id()}
        assert self.contours.styleManager().currentStyle() == "Ridge Default"
        assert "Muted Overlay" in self.contours.styleManager().styles()
        assert "Muted Overlay" in self.plants.styleManager().styles()

        assert theme_model.rename_theme("Overlay Mix", "Overlay Named", self.qp)
        assert theme_model.apply_theme_to_canvas("Overlay Named", project=self.qp)
        assert root.findLayer(self.plants.id()).itemVisibilityChecked() is True
        assert self.contours.styleManager().currentStyle() == "Ridge Overlay"

        # Group started unchecked in saved theme -> enabling layers in it must check the group on Apply
        g_phase = root.findGroup("Phase: Proposed")
        g_phase.setItemVisibilityChecked(False)
        assert theme_model.create_theme_from_canvas("Hidden Group", self.qp)
        assert theme_model.set_layers_in_theme(
            "Hidden Group",
            {self.contours.id(): (True, None), self.plants.id(): (True, None)},
            self.qp,
        )
        assert theme_model.apply_theme_to_canvas("Hidden Group", project=self.qp)
        assert g_phase.itemVisibilityChecked() is True
        assert root.findLayer(self.contours.id()).isVisible() is True
        assert root.findLayer(self.plants.id()).isVisible() is True

        # Unchecking all layers in the group unchecks the group on Apply
        assert theme_model.set_layers_in_theme(
            "Hidden Group",
            {self.contours.id(): (False, None), self.plants.id(): (False, None)},
            self.qp,
        )
        assert theme_model.apply_theme_to_canvas("Hidden Group", project=self.qp)
        assert g_phase.itemVisibilityChecked() is False

        assert theme_model.delete_theme("Hidden Group", self.qp)
        assert theme_model.delete_theme("Empty", self.qp)

        # Blank themes initialize group check metadata so Apply unchecks non-empty groups too
        g_phase.setItemVisibilityChecked(True)
        assert theme_model.create_blank_theme("ReallyEmpty", self.qp)
        assert self.qp.mapThemeCollection().mapThemeState("ReallyEmpty").hasCheckedStateInfo() is True
        assert theme_model.apply_theme_to_canvas("ReallyEmpty", project=self.qp)
        assert g_phase.itemVisibilityChecked() is False
        assert theme_model.delete_theme("ReallyEmpty", self.qp)

        # Inactive raster styles (singlebandgray opacity & singlecolor) render distinct preview icons
        with tempfile.NamedTemporaryFile(suffix=".asc", mode="w", delete=False) as tf:
            tf.write("ncols 2\nnrows 2\nxllcorner 0\nyllcorner 0\ncellsize 1\n1 2\n3 4\n")
            asc_path = tf.name
        try:
            rl = QgsRasterLayer(asc_path, "dem")
            assert rl.isValid()
            rmgr = rl.styleManager()
            rl.renderer().setOpacity(0.25)
            rmgr.addStyleFromLayer("FadedGray")
            rl.setRenderer(QgsRasterSingleColorRenderer(rl.dataProvider(), 1, QColor("#336699")))
            rmgr.addStyleFromLayer("BlueSolid")
            assert rmgr.currentStyle() == "default"

            def _rast_png(st_name: str) -> bytes:
                ba = QByteArray()
                buf = QBuffer(ba)
                buf.open(qt_enum(QIODevice, "OpenModeFlag", "WriteOnly"))
                style_icons.style_icon_for_layer(rl, st_name).pixmap(QSize(16, 16)).save(buf, "PNG")
                return bytes(ba)

            gray_px = _rast_png("FadedGray")
            blue_px = _rast_png("BlueSolid")
            assert gray_px and blue_px and gray_px != blue_px
        finally:
            os.remove(asc_path)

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
        for act in (
            main_w.new_act,
            main_w.rename_act,
            main_w.del_act,
            main_w.bulk_invert_act,
            main_w.visibility_act,
        ):
            assert not act.icon().isNull()
        assert not main_w.dup_act.icon().isNull()
        assert main_w.dup_act.isEnabled()
        assert isinstance(main_w.apply_btn, QPushButton)
        assert main_w.apply_btn.icon().isNull()
        assert main_w.apply_btn.text() == "Apply"
        # Shrinking theme_bar exposes overflow actions cleanly in the >> extension menu
        main_w.show()
        main_w.theme_bar.setMaximumWidth(30)
        QApplication.processEvents()
        ext_btn = main_w.theme_bar.findChild(QToolButton, "qt_toolbar_ext_button")
        assert ext_btn is not None and ext_btn.isVisible() and ext_btn.menu() is not None
        assert any(a.text() == "Refresh" for a in ext_btn.menu().actions())
        main_w.theme_bar.setMaximumWidth(16777215)
        main_w.hide()
        main_w.select_theme("Existing")
        assert main_w.layer_tree.headerItem().text(1) == "Style"
        assert not main_w.layer_tree.headerItem().icon(1).isNull()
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
        for k in range(combo.count()):
            if combo.itemText(k):
                assert not combo.itemIcon(k).isNull()
        add_idx = combo.findData(theme_widget._ADD_STYLE_SENTINEL)
        assert add_idx > 0
        assert combo.itemText(add_idx) == "Add Style…"

        def _icon_bytes(ic):
            ba = QByteArray()
            buf = QBuffer(ba)
            buf.open(qt_enum(QIODevice, "OpenModeFlag", "WriteOnly"))
            ic.pixmap(QSize(16, 16)).save(buf, "PNG")
            return bytes(ba)

        default_px = _icon_bytes(contours_item.icon(0))
        combo.setCurrentText("Ridge Overlay")
        QApplication.processEvents()
        overlay_px = _icon_bytes(contours_item.icon(0))
        assert default_px != overlay_px

        # Multi-rule categorized symbology also renders a valid style icon
        cat_lyr = QgsVectorLayer("Point?crs=EPSG:4326", "Species", "memory")
        cat_lyr.setRenderer(
            QgsCategorizedSymbolRenderer(
                "type",
                [
                    QgsRendererCategory("Tree", QgsMarkerSymbol.createSimple({"color": "green"}), "Tree"),
                    QgsRendererCategory("Shrub", QgsMarkerSymbol.createSimple({"color": "orange"}), "Shrub"),
                ],
            )
        )
        assert not style_icons.style_icon_for_layer(cat_lyr).isNull()

        entries = {e.layer_id: e for e in theme_model.theme_layer_entries("Existing", self.qp)}
        assert entries[self.contours.id()].style_name == "Ridge Overlay"

        # Multi-select Contours + Plants: hovering/clicking/focusing row combo must preserve multi-selection
        main_w.layer_tree.setCurrentItem(contours_item)
        contours_item.setSelected(True)
        plants_item.setSelected(True)
        QApplication.processEvents()
        assert main_w.bulk_sel_label.text() == "2 selected"
        combo.setFocus()
        c_pt = QPointF(combo.rect().center())
        c_gp = QPointF(combo.mapToGlobal(combo.rect().center()))
        QApplication.sendEvent(combo, QEvent(qt_enum(QEvent, "Type", "Enter")))
        QApplication.sendEvent(
            combo,
            QMouseEvent(
                qt_enum(QEvent, "Type", "MouseMove"),
                c_pt,
                c_gp,
                qt_enum(Qt, "MouseButton", "NoButton"),
                qt_enum(Qt, "MouseButton", "NoButton"),
                qt_enum(Qt, "KeyboardModifier", "NoModifier"),
            ),
        )
        QApplication.processEvents()
        assert set(main_w.selected_layer_ids()) == {self.contours.id(), self.plants.id()}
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

        # Re-fetch Contours row after bulk rebuilds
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

        # Selecting "Add Style…" from the dropdown opens the dialog (cancel restores prior style,
        # accept creates & assigns the new style offline without touching the canvas)
        add_idx = combo.findData(theme_widget._ADD_STYLE_SENTINEL)
        assert add_idx >= 0
        orig_get_text = theme_widget.QInputDialog.getText
        try:
            theme_widget.QInputDialog.getText = staticmethod(lambda *_a, **_kw: ("", False))
            combo.setCurrentIndex(add_idx)
            assert combo.currentText() == "Ridge Default"
            QApplication.processEvents()
            assert combo.currentText() == "Ridge Default"

            theme_widget.QInputDialog.getText = staticmethod(lambda *_a, **_kw: ("Dropdown Style", True))
            combo.setCurrentIndex(add_idx)
            QApplication.processEvents()
        finally:
            theme_widget.QInputDialog.getText = orig_get_text
        assert self.contours.styleManager().currentStyle() == "Ridge Default"
        entries = {e.layer_id: e for e in theme_model.theme_layer_entries("Existing", self.qp)}
        assert entries[self.contours.id()].style_name == "Dropdown Style"

        # Re-fetch Contours row after Dropdown Style rebuild, then test _add_named_style_to_selection
        contours_item = None
        for i in range(main_w.layer_tree.topLevelItemCount()):
            grp = main_w.layer_tree.topLevelItem(i)
            for j in range(grp.childCount()):
                ch = grp.child(j)
                if ch.text(0) == "Contours":
                    contours_item = ch
        assert contours_item is not None

        # Offline Add Named Style via widget assigns to active theme without touching canvas
        contours_item.setSelected(True)
        main_w._add_named_style_to_selection([self.contours.id()], "Permit Plan")
        assert self.contours.styleManager().currentStyle() == "Ridge Default"
        entries = {e.layer_id: e for e in theme_model.theme_layer_entries("Existing", self.qp)}
        assert entries[self.contours.id()].style_name == "Permit Plan"

        # Layer Properties pre-selects the theme's active named style ('Permit Plan') and restores 'Ridge Default'
        prop_win = QMainWindow()
        prop_iface = _FakeIface(prop_win)
        prop_w = ThemeOrganizerWidget(mode="main", iface=prop_iface, project=self.qp)
        prop_w.select_theme("Existing")
        assert self.contours.styleManager().currentStyle() == "Ridge Default"
        prop_w._open_layer_properties(self.contours.id())
        assert prop_iface.shown_properties == [(self.contours, "mOptsPage_Style", "Permit Plan")]
        assert self.contours.styleManager().currentStyle() == "Ridge Default"

        # Double-clicking layer name/symbol (column 0) also opens Layer Properties; group/col-1 do not
        prop_iface.shown_properties.clear()
        prop_grp = prop_w.layer_tree.topLevelItem(0)
        prop_contours = next(
            prop_grp.child(j) for j in range(prop_grp.childCount()) if prop_grp.child(j).text(0) == "Contours"
        )
        prop_w.layer_tree.itemDoubleClicked.emit(prop_grp, 0)
        prop_w.layer_tree.itemDoubleClicked.emit(prop_contours, 1)
        QApplication.processEvents()
        assert prop_iface.shown_properties == []
        prop_w.layer_tree.itemDoubleClicked.emit(prop_contours, 0)
        QApplication.processEvents()
        assert prop_iface.shown_properties == [(self.contours, "mOptsPage_Style", "Permit Plan")]
        assert self.contours.styleManager().currentStyle() == "Ridge Default"

        # If user adds/activates another style inside Layer Properties, canvas still restores prev_style
        orig_show = prop_iface.showLayerProperties

        def _switch_inside_props(lyr, page=""):
            orig_show(lyr, page)
            lyr.styleManager().addStyleFromLayer("TempInsideProps")
            lyr.styleManager().setCurrentStyle("TempInsideProps")

        prop_iface.showLayerProperties = _switch_inside_props
        prop_w._open_layer_properties(self.contours.id())
        assert self.contours.styleManager().currentStyle() == "Ridge Default"
        self.contours.styleManager().removeStyle("TempInsideProps")
        prop_iface.showLayerProperties = orig_show

        prop_w.cleanup()
        prop_win.deleteLater()

        # Re-fetch Contours row after _add_named_style_to_selection rebuild, verify combo right-click & scroll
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
        assert combo.contextMenuPolicy() == qt_enum(Qt, "ContextMenuPolicy", "CustomContextMenu")

        # Verify right-click on combo selects its layer row and routes to context menu
        opened_ctx = []
        orig_ctx = main_w._open_tree_context_menu
        main_w._open_tree_context_menu = lambda gpos, clicked_layer_id="": opened_ctx.append(clicked_layer_id)
        main_w._show_combo_context_menu(combo, contours_item, self.contours.id(), combo.rect().center())
        assert opened_ctx == [self.contours.id()]
        assert contours_item.isSelected() is True
        main_w._open_tree_context_menu = orig_ctx

        # Inspect context menu actions: "Edit Style…" label & no icon on "Set Named Style on Selected"
        seen_menus = []
        orig_exec = theme_widget.exec_compat
        theme_widget.exec_compat = lambda menu, *_a: seen_menus.append(
            [(a.text(), a.icon().isNull()) for a in menu.actions() if a.text()]
        )
        try:
            main_w._open_tree_context_menu(
                combo.mapToGlobal(combo.rect().center()), clicked_layer_id=self.contours.id()
            )
        finally:
            theme_widget.exec_compat = orig_exec
        assert len(seen_menus) == 1
        menu_items = dict(seen_menus[0])
        assert "Edit Style…" in menu_items
        assert "Layer Properties…" not in menu_items
        assert menu_items["Set Named Style on Selected"] is True

        # Verify scroll position is preserved across rebuilds
        main_w.layer_tree.setFixedHeight(45)
        main_w.show()
        QApplication.processEvents()
        vbar = main_w.layer_tree.verticalScrollBar()
        assert vbar.maximum() > 0
        vbar.setValue(vbar.maximum())
        before_scroll = vbar.value()
        main_w._add_named_style_to_selection([self.contours.id()], "Scrolled Style")
        QApplication.processEvents()
        assert main_w.layer_tree.verticalScrollBar().value() == before_scroll

        # Re-fetch Contours item after Scrolled Style rebuild and test single-row toggle
        main_w.layer_tree.clearSelection()
        contours_item = None
        for i in range(main_w.layer_tree.topLevelItemCount()):
            grp = main_w.layer_tree.topLevelItem(i)
            for j in range(grp.childCount()):
                ch = grp.child(j)
                if ch.text(0) == "Contours":
                    contours_item = ch
        assert contours_item is not None
        combo = main_w.layer_tree.itemWidget(contours_item, 1)

        # Mouse wheel over a closed Named Style dropdown must not change the style
        before_wheel_style = combo.currentText()
        wev = QWheelEvent(
            QPointF(5, 5),
            QPointF(5, 5),
            QPoint(0, 0),
            QPoint(0, -120),
            qt_enum(Qt, "MouseButton", "NoButton"),
            qt_enum(Qt, "KeyboardModifier", "NoModifier"),
            qt_enum(Qt, "ScrollPhase", "NoScrollPhase"),
            False,
        )
        combo.wheelEvent(wev)
        assert not wev.isAccepted()
        assert combo.currentText() == before_wheel_style

        contours_item.setCheckState(0, unchecked)
        QApplication.processEvents()
        entries = {e.layer_id: e for e in theme_model.theme_layer_entries("Existing", self.qp)}
        assert entries[self.contours.id()].visible is False
        assert self.qp.layerTreeRoot().findLayer(self.contours.id()).itemVisibilityChecked() is True

        # Non-checkbox setData (e.g. external icon swap calling DecorationRole mid-loop)
        # must NOT rebuild/clear the tree or overwrite PartiallyChecked group child visibility.
        model = main_w.layer_tree.model()
        rebuilds = []
        orig_rebuild = main_w._rebuild_layer_tree

        def spy_rebuild():
            rebuilds.append(1)
            orig_rebuild()

        main_w._rebuild_layer_tree = spy_rebuild
        try:
            grp_idx = model.index(0, 0)
            model.setData(
                grp_idx,
                QgsApplication.getThemeIcon("mActionRefresh.svg"),
                qt_enum(Qt, "ItemDataRole", "DecorationRole"),
            )
            QApplication.processEvents()
            assert rebuilds == []
            assert model.hasChildren(grp_idx)
            entries_after_icon = {e.layer_id: e for e in theme_model.theme_layer_entries("Existing", self.qp)}
            assert entries_after_icon[self.contours.id()].visible is False
            assert entries_after_icon[self.plants.id()].visible is True
        finally:
            main_w._rebuild_layer_tree = orig_rebuild

        # Selecting style on an unchecked row re-enables it cleanly
        combo.setCurrentText("Ridge Overlay")
        QApplication.processEvents()
        assert contours_item.checkState(0) == checked
        entries = {e.layer_id: e for e in theme_model.theme_layer_entries("Existing", self.qp)}
        assert entries[self.contours.id()].visible is True
        assert entries[self.contours.id()].style_name == "Ridge Overlay"

        # Group tri-state toggle turns all child layers in that group off/on in the theme
        # and defers rebuild out of QTreeWidgetItem::setData() so Qt C++ never touches freed items.
        main_w.set_all_filtered_visible(True)
        phase_grp = main_w.layer_tree.topLevelItem(0)
        assert phase_grp.text(0) == "Phase: Proposed"
        check_role = qt_enum(Qt, "ItemDataRole", "CheckStateRole")
        rebuilds_sync = []
        orig_rebuild2 = main_w._rebuild_layer_tree

        def spy_rebuild2():
            rebuilds_sync.append(1)
            orig_rebuild2()

        main_w._rebuild_layer_tree = spy_rebuild2
        try:
            grp_idx = model.index(0, 0)
            model.setData(grp_idx, unchecked, check_role)
            assert rebuilds_sync == []  # MUST NOT clear/rebuild synchronously inside setData()
            QApplication.processEvents()
            assert rebuilds_sync == [1]
        finally:
            main_w._rebuild_layer_tree = orig_rebuild2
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
        main_w.deleteLater()
        layout_w.deleteLater()
        QApplication.processEvents()

    def test_bulk_visibility_preserves_named_style_and_items_model_sync(self):
        lyr = QgsVectorLayer("Point?crs=EPSG:4326", "Styled", "memory")
        lyr.styleManager().addStyleFromLayer("Alt")
        lyr.styleManager().setCurrentStyle("default")
        self.qp.addMapLayer(lyr)

        theme_model.create_blank_theme("T", self.qp)
        theme_model.set_layer_in_theme("T", lyr.id(), visible=True, style_name="Alt", project=self.qp)
        # Updating visibility with style_name=None must preserve existing "Alt" style
        theme_model.set_layers_in_theme("T", {lyr.id(): (True, None)}, self.qp)
        entries = {e.layer_id: e for e in theme_model.theme_layer_entries("T", self.qp)}
        self.assertEqual(entries[lyr.id()].style_name, "Alt")

        # Removing a layout map item via itemsModel updates layouts_list via _schedule_reload
        layout = QgsPrintLayout(self.qp)
        layout.initializeDefaults()
        layout.setName("AuditLayout")
        m1 = QgsLayoutItemMap(layout)
        m1.setFollowVisibilityPreset(True)
        m1.setFollowVisibilityPresetName("T")
        layout.addLayoutItem(m1)
        self.qp.layoutManager().addLayout(layout)

        w = ThemeOrganizerWidget(mode="layout", layout=layout, project=self.qp)
        try:
            w.select_theme("T")
            self.assertEqual(w.layouts_group.title(), "Used in Layouts (1)")
            layout.removeLayoutItem(m1)
            self.assertTrue(w._reload_timer.isActive())
            w._reload_timer.stop()
            w.reload_all()
            self.assertEqual(w.layouts_group.title(), "Used in Layouts (0)")
        finally:
            w.cleanup()
            w.deleteLater()
            QApplication.processEvents()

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
        pl._main_panel.ensure_loaded()
        pl._main_panel._schedule_reload()
        iface.layoutDesignerWillBeClosed.emit(designer)
        pl.unload()
        QApplication.processEvents()
        assert pl._layout_docks == {}
        assert iface.toolbar_actions == []

        # Simulate in-place upgrade reload (`unload` -> immediate `initGui` -> show -> `unload`)
        pl2 = plugin.ThemeOrganizerPlugin(iface)
        pl2.initGui()
        pl2._toggle_main_dock(True)
        QApplication.processEvents()
        assert pl2._main_panel.layer_tree.topLevelItemCount() > 0
        # Deleting the layout before plugin unload (as during QGIS exit) must not crash disconnect()
        iface.layoutDesignerOpened.emit(designer)
        QApplication.processEvents()
        self.qp.layoutManager().removeLayout(layout)
        QApplication.processEvents()
        pl2.unload()
        QApplication.processEvents()
        des_win.close()
        main_win.close()
        des_win.deleteLater()
        main_win.deleteLater()
        QApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
