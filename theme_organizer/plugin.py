"""QGIS plugin entry managing Main Window and Print Layout Designer Theme Organizer docks."""

from __future__ import annotations

import os

from qgis.core import QgsApplication
from qgis.gui import QgsDockWidget
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QDockWidget, QMainWindow, QMenu

from .qt_compat import QAction, is_deleted, qt_enum
from .theme_widget import ThemeOrganizerWidget


def _plugin_icon() -> QIcon:
    path = os.path.join(os.path.dirname(__file__), "icons", "icon.svg")
    if os.path.exists(path):
        icon = QIcon(path)
        if not icon.isNull():
            return icon
    return QgsApplication.getThemeIcon("mActionShowAllLayers.svg")


class ThemeOrganizerPlugin:
    """QGIS plugin adding Theme Organizer docks to the Main Window and Print Layout Designers."""

    PLUGIN_NAME = "Theme Organizer"

    def __init__(self, iface) -> None:
        self.iface = iface
        self._disposed = False
        self._action: QAction | None = None
        self._main_dock: QgsDockWidget | None = None
        self._main_panel: ThemeOrganizerWidget | None = None
        # Map id(designer) -> (designer, dock, panel, view_menu, toggle_action)
        self._layout_docks: dict[int, tuple] = {}

    def initGui(self) -> None:
        """Create the main dock, register toolbar/menu actions, and attach to Layout Designers."""
        self._disposed = False
        icon = _plugin_icon()
        self._action = QAction(icon, self.PLUGIN_NAME, self.iface.mainWindow())
        self._action.setCheckable(True)
        self._action.setToolTip("Show/Hide Theme Organizer panel")
        self._action.triggered.connect(self._toggle_main_dock)

        self.iface.addPluginToMenu(self.PLUGIN_NAME, self._action)
        self.iface.addToolBarIcon(self._action)

        self._main_panel = ThemeOrganizerWidget(mode="main", iface=self.iface, defer_load=True)
        self._main_dock = QgsDockWidget(self.PLUGIN_NAME, self.iface.mainWindow())
        self._main_dock.setObjectName("ThemeOrganizerMainDock")
        left = qt_enum(Qt, "DockWidgetArea", "LeftDockWidgetArea")
        right = qt_enum(Qt, "DockWidgetArea", "RightDockWidgetArea")
        bottom = qt_enum(Qt, "DockWidgetArea", "BottomDockWidgetArea")
        self._main_dock.setAllowedAreas(left | right | bottom)
        self._main_dock.setWidget(self._main_panel)
        self._main_dock.visibilityChanged.connect(self._on_main_dock_visibility)
        self.iface.addDockWidget(right, self._main_dock)
        self._main_dock.hide()
        self._action.setChecked(self._main_dock.isVisible())

        opened = getattr(self.iface, "layoutDesignerOpened", None)
        if opened is not None:
            opened.connect(self._on_layout_designer_opened)
        closing = getattr(self.iface, "layoutDesignerWillBeClosed", None)
        if closing is not None:
            closing.connect(self._on_layout_designer_will_be_closed)
        if hasattr(self.iface, "openLayoutDesigners"):
            for designer in self.iface.openLayoutDesigners():
                self._attach_to_designer(designer)

    def unload(self) -> None:
        """Disconnect signals, detach all Layout Designer docks, and clean up Qt objects."""
        self._disposed = True
        for sig_name, slot in (
            ("layoutDesignerOpened", self._on_layout_designer_opened),
            ("layoutDesignerWillBeClosed", self._on_layout_designer_will_be_closed),
        ):
            if is_deleted(self.iface):
                break
            sig = getattr(self.iface, sig_name, None)
            if sig is not None:
                try:
                    sig.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass

        for key in list(self._layout_docks):
            self._detach_by_key(key)

        if self._main_dock is not None and not is_deleted(self._main_dock):
            try:
                self._main_dock.visibilityChanged.disconnect(self._on_main_dock_visibility)
            except (TypeError, RuntimeError):
                pass
            try:
                self._main_dock.hide()
                self._main_dock.setWidget(None)
            except RuntimeError:
                pass
            if not is_deleted(self.iface):
                try:
                    self.iface.removeDockWidget(self._main_dock)
                except RuntimeError:
                    pass
            if not is_deleted(self._main_dock):
                self._main_dock.deleteLater()
        self._main_dock = None

        if self._main_panel is not None:
            if not is_deleted(self._main_panel):
                self._main_panel.cleanup()
                self._main_panel.setParent(None)
                self._main_panel.deleteLater()
            self._main_panel = None

        if self._action is not None and not is_deleted(self._action):
            try:
                self._action.triggered.disconnect(self._toggle_main_dock)
            except (TypeError, RuntimeError):
                pass
            if not is_deleted(self.iface):
                try:
                    self.iface.removePluginMenu(self.PLUGIN_NAME, self._action)
                except RuntimeError:
                    pass
                try:
                    self.iface.removeToolBarIcon(self._action)
                except RuntimeError:
                    pass
            try:
                self._action.deleteLater()
            except RuntimeError:
                pass
        self._action = None

    def _toggle_main_dock(self, checked: bool) -> None:
        if self._disposed or self._main_dock is None or is_deleted(self._main_dock):
            return
        self._main_dock.setVisible(checked)
        if checked:
            if self._main_panel is not None and not is_deleted(self._main_panel):
                self._main_panel.ensure_loaded()
            self._main_dock.raise_()

    def _on_main_dock_visibility(self, visible: bool) -> None:
        if self._disposed:
            return
        if visible and self._main_panel is not None and not is_deleted(self._main_panel):
            self._main_panel.ensure_loaded()
        if self._action is not None and not is_deleted(self._action):
            self._action.setChecked(visible)

    def _on_layout_designer_opened(self, designer) -> None:
        if not self._disposed:
            self._attach_to_designer(designer)

    def _on_layout_designer_will_be_closed(self, designer) -> None:
        if designer is not None:
            self._detach_by_key(id(designer))

    def _attach_to_designer(self, designer) -> None:
        if self._disposed or designer is None or is_deleted(designer):
            return
        key = id(designer)
        if key in self._layout_docks:
            return

        win = designer.window()
        panel = ThemeOrganizerWidget(
            mode="layout",
            iface=self.iface,
            designer=designer,
            layout=designer.layout(),
        )
        dock = QgsDockWidget(self.PLUGIN_NAME, win)
        dock.setObjectName("ThemeOrganizerLayoutDock")
        left = qt_enum(Qt, "DockWidgetArea", "LeftDockWidgetArea")
        right = qt_enum(Qt, "DockWidgetArea", "RightDockWidgetArea")
        bottom = qt_enum(Qt, "DockWidgetArea", "BottomDockWidgetArea")
        dock.setAllowedAreas(left | right | bottom)
        dock.setWidget(panel)
        designer.addDockWidget(right, dock)

        if isinstance(win, QMainWindow) and not is_deleted(win):
            item_dock = self._find_item_properties_dock(win, dock)
            if item_dock is not None:
                win.tabifyDockWidget(item_dock, dock)
            dock.show()
            dock.raise_()

        toggle_act = dock.toggleViewAction()
        toggle_act.setIcon(_plugin_icon())
        target_menu = self._find_layout_panels_menu(designer)
        if target_menu is not None and not is_deleted(target_menu):
            if toggle_act not in target_menu.actions():
                target_menu.addAction(toggle_act)

        self._layout_docks[key] = (designer, dock, panel, target_menu, toggle_act)

    @staticmethod
    def _find_item_properties_dock(win: QMainWindow, exclude_dock: QDockWidget) -> QDockWidget | None:
        docks = [d for d in win.findChildren(QDockWidget) if d is not exclude_dock and not is_deleted(d)]
        for d in docks:
            if d.objectName().lower() in ("mitemdock", "itemdock", "itempropertiesdock"):
                return d
        for d in docks:
            if "item properties" in d.windowTitle().replace("&", "").strip().lower():
                return d
        for d in docks:
            obj_name = d.objectName().lower()
            title = d.windowTitle().replace("&", "").strip().lower()
            if obj_name in ("mlayoutdock", "layoutdock") or title == "layout":
                return d
        return None

    @staticmethod
    def _find_layout_panels_menu(designer) -> QMenu | None:
        view_menu = None
        try:
            view_menu = designer.viewMenu()
        except Exception:
            view_menu = None
        if view_menu is None or is_deleted(view_menu):
            return None
        for act in view_menu.actions():
            sub = act.menu()
            if sub is not None and not is_deleted(sub):
                obj_name = sub.objectName().lower()
                text = act.text().replace("&", "").strip().lower()
                if "panel" in obj_name or "panel" in text:
                    return sub
        return view_menu

    def _detach_by_key(self, key: int) -> None:
        entry = self._layout_docks.pop(key, None)
        if entry is None:
            return
        designer, dock, panel, view_menu, toggle_act = entry
        if panel is not None and not is_deleted(panel):
            panel.cleanup()
        if (
            view_menu is not None
            and not is_deleted(view_menu)
            and toggle_act is not None
            and not is_deleted(toggle_act)
        ):
            try:
                view_menu.removeAction(toggle_act)
            except RuntimeError:
                pass
        if dock is not None and not is_deleted(dock):
            try:
                dock.hide()
                dock.setWidget(None)
            except RuntimeError:
                pass
            if designer is not None and not is_deleted(designer):
                try:
                    designer.removeDockWidget(dock)
                except RuntimeError:
                    pass
        if panel is not None and not is_deleted(panel):
            panel.setParent(None)
            panel.deleteLater()
        if dock is not None and not is_deleted(dock):
            dock.deleteLater()
