"""Dockable Theme Organizer widget shared by the Main Window and Print Layout Designers."""

from __future__ import annotations

from qgis.core import QgsApplication, QgsLayout, QgsLayoutItemMap, QgsLayoutItemRegistry, QgsProject
from qgis.gui import QgsCollapsibleGroupBox, QgsFilterLineEdit, QgsLayoutItemComboBox
from qgis.PyQt.QtCore import QSize, Qt, QTimer
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QToolBar,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import layout_links, style_icons, theme_model
from .qt_compat import QAction, exec_compat, is_deleted, qt_enum

_ROLE_KIND = qt_enum(Qt, "ItemDataRole", "UserRole")
_ROLE_ID = _ROLE_KIND + 1
_ADD_STYLE_SENTINEL = "__theme_organizer_add_style__"
_NO_THEME_LABEL = "(Follows main map canvas)"


def _combo_style_name(combo) -> str | None:
    """Return the active real named style from a row's style combo box."""
    if not isinstance(combo, QComboBox) or not combo.isEnabled():
        return None
    if combo.currentData() == _ADD_STYLE_SENTINEL:
        prev = combo.property("_prev_style")
        return str(prev) if prev else None
    return combo.currentText()


def _theme_icon(name: str, fallback: str = "mActionShowAllLayers.svg"):
    icon = QgsApplication.getThemeIcon(name)
    if icon is not None and not icon.isNull():
        return icon
    return QgsApplication.getThemeIcon(fallback)


class _NoWheelComboBox(QComboBox):
    """Ignore mouse wheel events while closed so scrolling lists never alters selections."""

    def wheelEvent(self, event) -> None:
        view = self.view()
        if view is not None and view.isVisible():
            super().wheelEvent(event)
        else:
            event.ignore()


class ThemeOrganizerWidget(QWidget):
    """Manage Map Themes, per-layer named styles, bulk visibility, and Layout bindings offline."""

    def __init__(
        self,
        mode: str = "main",
        iface=None,
        designer=None,
        layout: QgsLayout | None = None,
        project: QgsProject | None = None,
        parent: QWidget | None = None,
        *,
        defer_load: bool = False,
    ) -> None:
        super().__init__(parent)
        if mode not in ("main", "layout"):
            raise ValueError(f"Unsupported mode: {mode}")

        self.mode = mode
        self.iface = iface
        self.designer = designer
        self._layout = layout or (designer.layout() if designer is not None else None)
        self._project = project or (
            self._layout.project()
            if self._layout is not None and self._layout.project() is not None
            else QgsProject.instance()
        )
        self._disposed = False
        self._reloading = False
        self._needs_initial_load = bool(defer_load)
        self._selected_theme = ""
        self._expanded_groups: dict[tuple[str, ...], bool] = {}
        self._expected_checks: dict[tuple, object] = {}
        self._pending_tree_rebuild = False
        self._style_mgr_conns: list[tuple[object, object, object]] = []
        self._project_conns: list[tuple[object, object, object]] = []

        self._reload_timer = QTimer(self)
        self._reload_timer.setSingleShot(True)
        self._reload_timer.setInterval(80)
        self._reload_timer.timeout.connect(self.reload_all)

        self._tree_sync_timer = QTimer(self)
        self._tree_sync_timer.setSingleShot(True)
        self._tree_sync_timer.setInterval(0)
        self._tree_sync_timer.timeout.connect(self._flush_tree_sync)

        self._build_ui()
        self._connect_signals()
        if not defer_load:
            self.reload_all()
            if self.mode == "layout":
                self._sync_from_selected_layout_item()

    def ensure_loaded(self) -> None:
        """Populate themes and layer icons on first display when constructed with `defer_load=True`."""
        if self._disposed or is_deleted(self) or not self._needs_initial_load:
            return
        self._needs_initial_load = False
        self.reload_all()
        if self.mode == "layout":
            self._sync_from_selected_layout_item()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().showEvent(event)
        if self._needs_initial_load and not self._disposed and not is_deleted(self):
            QTimer.singleShot(0, self.ensure_loaded)

    # ------------------------------------------------------------------
    # UI helpers
    # ------------------------------------------------------------------

    def _icon_size(self) -> QSize:
        # Match panel tree/combo/push-button icon size (iface.iconSize() is for main toolbars and oversized in docks).
        return QSize(16, 16)

    def _make_toolbar(self) -> QToolBar:
        bar = QToolBar(self)
        bar.setMovable(False)
        bar.setFloatable(False)
        bar.setIconSize(self._icon_size())
        bar.setStyleSheet("QToolBar { border: 0px; spacing: 2px; padding: 0px; }")
        return bar

    def _add_toolbar_action(
        self,
        bar: QToolBar,
        icon_name: str,
        text: str,
        tooltip: str,
        slot=None,
        *,
        text_beside_icon: bool = False,
        menu: QMenu | None = None,
    ) -> QAction:
        icon = _theme_icon(icon_name)
        act = QAction(icon, text, bar)
        act.setToolTip(tooltip)
        if menu is not None:
            act.setMenu(menu)
        if slot is not None:
            act.triggered.connect(slot)
        bar.addAction(act)
        btn = bar.widgetForAction(act)
        if isinstance(btn, QToolButton):
            if text_beside_icon or icon.isNull():
                btn.setToolButtonStyle(qt_enum(Qt, "ToolButtonStyle", "ToolButtonTextBesideIcon"))
            if menu is not None:
                btn.setPopupMode(qt_enum(QToolButton, "ToolButtonPopupMode", "InstantPopup"))
        return act

    def _make_icon_btn(
        self,
        icon_name: str,
        text: str,
        tooltip: str,
        slot=None,
        *,
        text_beside_icon: bool = False,
    ) -> QToolButton:
        btn = QToolButton(self)
        btn.setAutoRaise(True)
        btn.setIconSize(self._icon_size())
        icon = _theme_icon(icon_name)
        if not icon.isNull():
            btn.setIcon(icon)
        btn.setText(text)
        btn.setToolTip(tooltip)
        if text_beside_icon or icon.isNull():
            btn.setToolButtonStyle(qt_enum(Qt, "ToolButtonStyle", "ToolButtonTextBesideIcon"))
        if slot is not None:
            btn.clicked.connect(slot)
        return btn

    # ------------------------------------------------------------------
    # UI setup
    # ------------------------------------------------------------------

    def _configure_shrinkable_combo(self, combo: QComboBox, *, min_width: int = 0, min_chars: int = 6) -> None:
        if min_width > 0:
            combo.setMinimumWidth(min_width)
        combo.setSizeAdjustPolicy(qt_enum(QComboBox, "SizeAdjustPolicy", "AdjustToMinimumContentsLengthWithIcon"))
        combo.setMinimumContentsLength(min_chars)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(5)

        self.map_combo: QgsLayoutItemComboBox | None = None
        self.frame_theme_combo: QComboBox | None = None
        self.new_for_frame_btn: QToolButton | None = None
        if self.mode == "layout":
            self._build_layout_frame_box(root)

        self._build_theme_bar(root)
        self._build_filter_row(root)
        self._build_layer_tree(root)
        self._build_visibility_bar(root)
        self._build_bulk_group(root)
        self._build_layouts_group(root)

    def _build_layout_frame_box(self, root: QVBoxLayout) -> None:
        frame_box = QgsCollapsibleGroupBox("Active Layout Map Frame", self)
        frame_layout = QVBoxLayout(frame_box)
        frame_layout.setContentsMargins(6, 6, 6, 6)
        frame_layout.setSpacing(4)

        row1 = QHBoxLayout()
        row1.setSpacing(4)
        row1.addWidget(QLabel("Map:"))
        self.map_combo = QgsLayoutItemComboBox(frame_box)
        self.map_combo.setCurrentLayout(self._layout)
        self.map_combo.setItemType(qt_enum(QgsLayoutItemRegistry, "ItemType", "LayoutMap"))
        self.map_combo.setAllowEmptyItem(False)
        self._configure_shrinkable_combo(self.map_combo, min_chars=6)
        row1.addWidget(self.map_combo, 1)
        frame_layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(4)
        row2.addWidget(QLabel("Uses theme:"))
        self.frame_theme_combo = _NoWheelComboBox(frame_box)
        self._configure_shrinkable_combo(self.frame_theme_combo, min_chars=6)
        self.frame_theme_combo.setToolTip("Assign a Map Theme to this layout map frame")
        row2.addWidget(self.frame_theme_combo, 1)
        self.new_for_frame_btn = self._make_icon_btn(
            "symbologyAdd.svg",
            "New",
            "Create a new theme from the main canvas and assign it to this map frame",
            self._create_theme_for_active_map,
            text_beside_icon=True,
        )
        row2.addWidget(self.new_for_frame_btn)
        frame_layout.addLayout(row2)
        root.addWidget(frame_box)

    def _build_theme_bar(self, root: QVBoxLayout) -> None:
        theme_row = QHBoxLayout()
        theme_row.setSpacing(3)
        theme_row.addWidget(QLabel("Theme:"))
        self.theme_combo = _NoWheelComboBox(self)
        self._configure_shrinkable_combo(self.theme_combo, min_width=75, min_chars=6)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_combo_changed)
        theme_row.addWidget(self.theme_combo, 1)

        self.theme_bar = self._make_toolbar()
        new_menu = QMenu(self.theme_bar)
        act_canvas = QAction(_theme_icon("mActionShowAllLayers.svg"), "From Current Canvas…", new_menu)
        act_canvas.triggered.connect(lambda: self._create_theme(blank=False))
        act_blank = QAction(_theme_icon("mActionHideAllLayers.svg"), "Blank Theme…", new_menu)
        act_blank.triggered.connect(lambda: self._create_theme(blank=True))
        self.dup_act = QAction(_theme_icon("mActionDuplicateLayout.svg"), "Duplicate Current Theme…", new_menu)
        self.dup_act.triggered.connect(self._duplicate_theme)
        new_menu.addAction(act_canvas)
        new_menu.addAction(act_blank)
        new_menu.addSeparator()
        new_menu.addAction(self.dup_act)

        self.new_act = self._add_toolbar_action(
            self.theme_bar, "symbologyAdd.svg", "New", "Create or duplicate a Map Theme", menu=new_menu
        )
        self.rename_act = self._add_toolbar_action(
            self.theme_bar, "mActionEditTable.svg", "Rename", "Rename the selected Map Theme", self._rename_theme
        )
        self.del_act = self._add_toolbar_action(
            self.theme_bar,
            "mActionDeleteSelected.svg",
            "Delete",
            "Delete the selected Map Theme",
            self._delete_theme,
        )
        self.refresh_act = self._add_toolbar_action(
            self.theme_bar, "mActionRefresh.svg", "Refresh", "Reload themes, layers, and layouts", self.reload_all
        )
        self.apply_btn = QPushButton("Apply", self)
        self.apply_btn.setToolTip("Apply this theme to the main QGIS map canvas")
        self.apply_btn.clicked.connect(self._apply_to_canvas)

        theme_row.addWidget(self.theme_bar)
        theme_row.addWidget(self.apply_btn)
        root.addLayout(theme_row)

    def _build_filter_row(self, root: QVBoxLayout) -> None:
        filter_row = QHBoxLayout()
        filter_row.setSpacing(4)
        self.filter_edit = QgsFilterLineEdit(self)
        self.filter_edit.setShowSearchIcon(True)
        self.filter_edit.setShowClearButton(True)
        self.filter_edit.setPlaceholderText("Filter layers, groups, or styles...")
        self.filter_edit.textChanged.connect(self._rebuild_layer_tree)
        filter_row.addWidget(self.filter_edit, 1)

        self.filter_vis_combo = _NoWheelComboBox(self)
        self.filter_vis_combo.setToolTip("Filter layers by visibility inside the selected theme")
        self.filter_vis_combo.addItem("All Layers", "all")
        self.filter_vis_combo.addItem("Visible in Theme", "visible")
        self.filter_vis_combo.addItem("Hidden in Theme", "hidden")
        self.filter_vis_combo.currentIndexChanged.connect(self._rebuild_layer_tree)
        filter_row.addWidget(self.filter_vis_combo)
        root.addLayout(filter_row)

    def _build_layer_tree(self, root: QVBoxLayout) -> None:
        self.layer_tree = QTreeWidget(self)
        self.layer_tree.setColumnCount(2)
        self.layer_tree.setHeaderLabels(["Layer", "Style"])
        header_item = self.layer_tree.headerItem()
        if header_item is not None:
            header_item.setIcon(1, _theme_icon("propertyicons/stylepreset.svg", "mActionStyleManager.svg"))
        self.layer_tree.setSelectionMode(qt_enum(QAbstractItemView, "SelectionMode", "ExtendedSelection"))
        self.layer_tree.setSelectionBehavior(qt_enum(QAbstractItemView, "SelectionBehavior", "SelectRows"))
        self.layer_tree.setUniformRowHeights(False)
        self.layer_tree.setAlternatingRowColors(True)
        self.layer_tree.setRootIsDecorated(True)
        self.layer_tree.setContextMenuPolicy(qt_enum(Qt, "ContextMenuPolicy", "CustomContextMenu"))
        header = self.layer_tree.header()
        header.setSectionResizeMode(0, qt_enum(QHeaderView, "ResizeMode", "Stretch"))
        header.setSectionResizeMode(1, qt_enum(QHeaderView, "ResizeMode", "Interactive"))
        self.layer_tree.setColumnWidth(1, 110)
        self.layer_tree.itemChanged.connect(self._on_tree_item_changed)
        self.layer_tree.itemDoubleClicked.connect(self._on_tree_item_double_clicked)
        self.layer_tree.itemSelectionChanged.connect(self._update_bulk_controls)
        self.layer_tree.customContextMenuRequested.connect(self._show_tree_context_menu)
        self.layer_tree.itemExpanded.connect(lambda it: self._record_group_expanded(it, True))
        self.layer_tree.itemCollapsed.connect(lambda it: self._record_group_expanded(it, False))
        root.addWidget(self.layer_tree, 1)

    def _build_visibility_bar(self, root: QVBoxLayout) -> None:
        self.vis_bar = self._make_toolbar()
        self.bulk_sel_label = QLabel("0 selected", self)
        self.bulk_show_act = self._add_toolbar_action(
            self.vis_bar, "mActionShowSelectedLayers.svg", "Show", "Show selected layers in theme", self.show_selected
        )
        self.bulk_hide_act = self._add_toolbar_action(
            self.vis_bar, "mActionHideSelectedLayers.svg", "Hide", "Hide selected layers in theme", self.hide_selected
        )
        self.bulk_toggle_act = self._add_toolbar_action(
            self.vis_bar,
            "mActionToggleSelectedLayers.svg",
            "Toggle",
            "Toggle selected layers in theme",
            self.toggle_selected,
        )
        self.bulk_isolate_act = self._add_toolbar_action(
            self.vis_bar,
            "mActionHideDeselectedLayers.svg",
            "Isolate",
            "Show only selected layers in theme",
            self.isolate_selected,
        )
        self.bulk_invert_act = self._add_toolbar_action(
            self.vis_bar,
            "mActionInvertSelection.svg",
            "Invert",
            "Invert visibility of filtered layers",
            self.invert_filtered,
        )
        self.vis_bar.addSeparator()
        self.visibility_menu = QMenu(self.vis_bar)
        self.visibility_menu.aboutToShow.connect(self._populate_visibility_menu)
        self.visibility_act = self._add_toolbar_action(
            self.vis_bar,
            "mActionShowAllLayers.svg",
            "Visibility",
            "More bulk visibility actions (Show/Hide/Isolate/Invert)",
            text_beside_icon=True,
            menu=self.visibility_menu,
        )

        vis_row = QHBoxLayout()
        vis_row.setSpacing(4)
        vis_row.addWidget(self.bulk_sel_label, 1)
        vis_row.addWidget(self.vis_bar)
        root.addLayout(vis_row)

    def _build_bulk_group(self, root: QVBoxLayout) -> None:
        self.bulk_group = QgsCollapsibleGroupBox("Bulk Edit", self)
        self.bulk_group.setCollapsed(True)
        bulk_v = QVBoxLayout(self.bulk_group)
        bulk_v.setContentsMargins(6, 6, 6, 6)
        bulk_v.setSpacing(4)

        bulk_style_row = QHBoxLayout()
        bulk_style_row.setSpacing(4)
        bulk_style_row.addWidget(QLabel("Style:"))
        self.bulk_style_combo = _NoWheelComboBox(self.bulk_group)
        self._configure_shrinkable_combo(self.bulk_style_combo, min_chars=8)
        self.bulk_style_combo.setToolTip("Named style to apply to selected (or visible filtered) layers")
        bulk_style_row.addWidget(self.bulk_style_combo, 1)

        self.bulk_apply_style_btn = QPushButton("Apply Style", self.bulk_group)
        self.bulk_apply_style_btn.setIcon(_theme_icon("symbologyEdit.svg"))
        self.bulk_apply_style_btn.setToolTip(
            "Set this named style on all selected layers (or all visible filtered layers if none selected)"
        )
        self.bulk_apply_style_btn.clicked.connect(self._bulk_apply_style)
        bulk_style_row.addWidget(self.bulk_apply_style_btn)
        bulk_v.addLayout(bulk_style_row)

        bulk_actions_row = QHBoxLayout()
        bulk_actions_row.setSpacing(4)
        self.new_style_btn = self._make_icon_btn(
            "symbologyAdd.svg",
            "New Style…",
            "Create a new named style on selected (or visible filtered) layers without changing the canvas",
            self._prompt_add_named_style,
            text_beside_icon=True,
        )
        bulk_actions_row.addWidget(self.new_style_btn)

        self.push_themes_btn = self._make_icon_btn(
            "mActionDuplicateLayout.svg",
            "To Themes…",
            "Copy selected layers' visibility and styles into other Map Themes",
            self._push_selection_to_themes,
            text_beside_icon=True,
        )
        bulk_actions_row.addWidget(self.push_themes_btn)
        bulk_actions_row.addStretch(1)
        bulk_v.addLayout(bulk_actions_row)
        root.addWidget(self.bulk_group)

    def _build_layouts_group(self, root: QVBoxLayout) -> None:
        self.layouts_group = QgsCollapsibleGroupBox("Used in Layouts (0)", self)
        layouts_vbox = QVBoxLayout(self.layouts_group)
        layouts_vbox.setContentsMargins(6, 6, 6, 6)
        layouts_vbox.setSpacing(4)

        self.layouts_list = QListWidget(self.layouts_group)
        self.layouts_list.setMaximumHeight(110)
        self.layouts_list.itemDoubleClicked.connect(self._on_layout_item_activated)
        layouts_vbox.addWidget(self.layouts_list)

        self.assign_btn: QPushButton | None = None
        if self.mode == "main":
            self.assign_btn = QPushButton("Assign Theme to Layout Map…", self.layouts_group)
            self.assign_btn.setIcon(_theme_icon("mIconLayout.svg"))
            self.assign_btn.setToolTip("Bind any Print Layout map frame to the selected theme")
            self.assign_btn.clicked.connect(self._assign_to_layout_map)
            layouts_vbox.addWidget(self.assign_btn)

        root.addWidget(self.layouts_group)

    # ------------------------------------------------------------------
    # Signal wiring & teardown
    # ------------------------------------------------------------------

    def _connect(self, owner, signal, slot) -> None:
        signal.connect(slot)
        self._project_conns.append((owner, signal, slot))

    def _connect_signals(self) -> None:
        themes = self._project.mapThemeCollection()
        self._connect(themes, themes.mapThemesChanged, self._schedule_reload)
        if hasattr(themes, "mapThemeChanged"):
            self._connect(themes, themes.mapThemeChanged, self._on_external_theme_changed)

        tree_root = self._project.layerTreeRoot()
        self._connect(tree_root, tree_root.addedChildren, self._schedule_reload)
        self._connect(tree_root, tree_root.removedChildren, self._schedule_reload)
        self._connect(tree_root, tree_root.nameChanged, self._schedule_reload)

        lm = self._project.layoutManager()
        self._connect(lm, lm.layoutAdded, self._schedule_reload)
        self._connect(lm, lm.layoutRemoved, self._schedule_reload)
        if hasattr(lm, "layoutRenamed"):
            self._connect(lm, lm.layoutRenamed, self._schedule_reload)

        if self.mode == "layout":
            if self.map_combo is not None:
                self._connect(self.map_combo, self.map_combo.itemChanged, self._on_map_combo_changed)
            if self.frame_theme_combo is not None:
                self._connect(
                    self.frame_theme_combo,
                    self.frame_theme_combo.currentIndexChanged,
                    self._on_frame_theme_changed,
                )
            if self._layout is not None and not is_deleted(self._layout):
                if hasattr(self._layout, "selectionChanged"):
                    self._connect(self._layout, self._layout.selectionChanged, self._sync_from_selected_layout_item)
                if hasattr(self._layout, "itemAdded"):
                    self._connect(self._layout, self._layout.itemAdded, self._schedule_reload)
                items_model_fn = getattr(self._layout, "itemsModel", None)
                if callable(items_model_fn):
                    items_model = items_model_fn()
                    if items_model is not None and not is_deleted(items_model):
                        for sig in (items_model.rowsInserted, items_model.rowsRemoved, items_model.dataChanged):
                            self._connect(items_model, sig, self._schedule_reload)

    def _disconnect_style_managers(self) -> None:
        for sig, slot, mgr in self._style_mgr_conns:
            if is_deleted(mgr):
                continue
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._style_mgr_conns.clear()

    def _watch_layer_styles(self) -> None:
        self._disconnect_style_managers()
        for lyr in self._project.mapLayers().values():
            for name in ("rendererChanged", "opacityChanged", "styleChanged"):
                sig = getattr(lyr, name, None)
                if sig is not None:
                    sig.connect(self._schedule_reload)
                    self._style_mgr_conns.append((sig, self._schedule_reload, lyr))
            mgr = lyr.styleManager() if hasattr(lyr, "styleManager") else None
            if mgr is None or is_deleted(mgr):
                continue
            for name in ("styleAdded", "styleRemoved", "styleRenamed"):
                sig = getattr(mgr, name, None)
                if sig is not None:
                    sig.connect(self._schedule_reload)
                    self._style_mgr_conns.append((sig, self._schedule_reload, mgr))

    def cleanup(self) -> None:
        """Disconnect signals and stop pending timers before widget disposal."""
        if self._disposed:
            return
        self._disposed = True
        try:
            self._reload_timer.stop()
        except RuntimeError:
            pass
        try:
            self._tree_sync_timer.stop()
        except RuntimeError:
            pass
        self._expected_checks.clear()
        self._disconnect_style_managers()
        for owner, sig, slot in self._project_conns:
            if is_deleted(owner):
                continue
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._project_conns.clear()
        if not is_deleted(self.layer_tree):
            try:
                self.layer_tree.blockSignals(True)
                self.layer_tree.clear()
                self.layer_tree.blockSignals(False)
            except RuntimeError:
                pass

    # ------------------------------------------------------------------
    # Refresh & synchronization
    # ------------------------------------------------------------------

    def _schedule_reload(self, *_args) -> None:
        if self._disposed or is_deleted(self) or self._reloading:
            return
        if not is_deleted(self._reload_timer):
            self._reload_timer.start()

    def _on_external_theme_changed(self, name: str) -> None:
        if self._disposed or is_deleted(self) or self._reloading:
            return
        if name == self._selected_theme:
            self._schedule_reload()

    def active_theme(self) -> str:
        """Return the currently selected Map Theme name (or '')."""
        return self._selected_theme

    def select_theme(self, theme_name: str) -> None:
        """Programmatically select `theme_name` in the editor."""
        if self._disposed:
            return
        idx = self.theme_combo.findText(theme_name)
        if idx >= 0:
            self.theme_combo.setCurrentIndex(idx)

    def _sync_theme_controls(self) -> None:
        has_theme = bool(self._selected_theme)
        for widget in (
            self.dup_act,
            self.rename_act,
            self.del_act,
            self.apply_btn,
            self.visibility_act,
            self.filter_vis_combo,
        ):
            widget.setEnabled(has_theme)
        if self.assign_btn is not None:
            self.assign_btn.setEnabled(has_theme and bool(layout_links.list_layout_bindings(self._project)))

    def reload_all(self) -> None:
        """Synchronize theme lists, layer rows, bulk controls, and layout usage from QGIS state."""
        if self._disposed or is_deleted(self):
            return
        self._needs_initial_load = False
        self._reloading = True
        try:
            themes = theme_model.list_themes(self._project)
            want = self._selected_theme if self._selected_theme in themes else (themes[0] if themes else "")
            self.theme_combo.blockSignals(True)
            self.theme_combo.clear()
            self.theme_combo.addItems(themes)
            if want:
                self.theme_combo.setCurrentText(want)
            self.theme_combo.blockSignals(False)
            self._selected_theme = self.theme_combo.currentText() if themes else ""

            if self.frame_theme_combo is not None:
                self._refresh_frame_theme_combo(themes)

            self._sync_theme_controls()
            self._watch_layer_styles()
            self._rebuild_layer_tree()
            self._rebuild_layouts_list()
        finally:
            self._reloading = False
        self._update_bulk_controls()

    def _refresh_frame_theme_combo(self, themes: list[str] | None = None) -> None:
        if self.frame_theme_combo is None or self.map_combo is None:
            return
        themes = theme_model.list_themes(self._project) if themes is None else themes
        item = self.map_combo.currentItem()
        bound = layout_links.map_theme_for_item(item)
        self.frame_theme_combo.blockSignals(True)
        self.frame_theme_combo.clear()
        self.frame_theme_combo.addItem(_NO_THEME_LABEL, "")
        for name in themes:
            self.frame_theme_combo.addItem(name, name)
        idx = self.frame_theme_combo.findData(bound) if bound else 0
        if bound and idx < 0:
            self.frame_theme_combo.addItem(f"{bound} (missing)", bound)
            idx = self.frame_theme_combo.findData(bound)
        self.frame_theme_combo.setCurrentIndex(max(0, idx))
        self.frame_theme_combo.setEnabled(isinstance(item, QgsLayoutItemMap))
        self.frame_theme_combo.blockSignals(False)
        if self.new_for_frame_btn is not None:
            self.new_for_frame_btn.setEnabled(isinstance(item, QgsLayoutItemMap))

    def _on_theme_combo_changed(self, _idx: int) -> None:
        if self._disposed or is_deleted(self) or self._reloading:
            return
        self._selected_theme = self.theme_combo.currentText()
        self._sync_theme_controls()
        self._rebuild_layer_tree()
        self._rebuild_layouts_list()
        self._update_bulk_controls()

    def _on_map_combo_changed(self, item) -> None:
        if self._disposed or is_deleted(self) or self._reloading:
            return
        self._refresh_frame_theme_combo()
        bound = layout_links.map_theme_for_item(item)
        if bound:
            self.select_theme(bound)

    def _on_frame_theme_changed(self, _idx: int) -> None:
        if (
            self._disposed
            or is_deleted(self)
            or self._reloading
            or self.map_combo is None
            or self.frame_theme_combo is None
        ):
            return
        item = self.map_combo.currentItem()
        if not isinstance(item, QgsLayoutItemMap):
            return
        theme_name = str(self.frame_theme_combo.currentData() or "")
        layout_links.assign_theme_to_map_item(item, theme_name)
        if theme_name:
            self.select_theme(theme_name)
        self._rebuild_layouts_list()

    def _sync_from_selected_layout_item(self, *_args) -> None:
        if (
            self._disposed
            or is_deleted(self)
            or self._layout is None
            or is_deleted(self._layout)
            or self.map_combo is None
        ):
            return
        selected = [it for it in self._layout.selectedLayoutItems() if isinstance(it, QgsLayoutItemMap)]
        if selected:
            self.map_combo.setItem(selected[0])
            bound = layout_links.map_theme_for_item(selected[0])
            self._refresh_frame_theme_combo()
            if bound:
                self.select_theme(bound)

    # ------------------------------------------------------------------
    # Selection & filtered-layer helpers
    # ------------------------------------------------------------------

    def _iter_layer_items(self) -> list[QTreeWidgetItem]:
        out: list[QTreeWidgetItem] = []

        def walk(item: QTreeWidgetItem) -> None:
            if item.data(0, _ROLE_KIND) == "layer":
                out.append(item)
            for i in range(item.childCount()):
                walk(item.child(i))

        for i in range(self.layer_tree.topLevelItemCount()):
            walk(self.layer_tree.topLevelItem(i))
        return out

    def selected_layer_ids(self) -> list[str]:
        """Return unique layer IDs covered by selected layer or group rows in the tree."""
        lids: list[str] = []
        seen: set[str] = set()

        def collect(item: QTreeWidgetItem) -> None:
            kind = item.data(0, _ROLE_KIND)
            if kind == "layer":
                lid = str(item.data(0, _ROLE_ID) or "")
                if lid and lid not in seen:
                    seen.add(lid)
                    lids.append(lid)
            elif kind == "group":
                for i in range(item.childCount()):
                    collect(item.child(i))

        for item in self.layer_tree.selectedItems():
            collect(item)
        return lids

    def filtered_layer_ids(self) -> list[str]:
        """Return all layer IDs currently shown in the tree (respecting filter text)."""
        return [str(it.data(0, _ROLE_ID) or "") for it in self._iter_layer_items() if it.data(0, _ROLE_ID)]

    def _available_styles_for(self, layer_ids: list[str]) -> list[str]:
        ordered: list[str] = []
        seen: set[str] = set()
        for lid in layer_ids:
            lyr = self._project.mapLayer(lid)
            mgr = lyr.styleManager() if lyr is not None and hasattr(lyr, "styleManager") else None
            if mgr is None:
                continue
            for st in mgr.styles():
                if st not in seen:
                    seen.add(st)
                    ordered.append(st)
        return ordered

    def _style_target_layer_ids(self, sel: list[str] | None = None, *, fallback_filtered: bool = False) -> list[str]:
        """Return selected layer IDs, else checked layer IDs (with optional filtered fallback)."""
        selected = self.selected_layer_ids() if sel is None else sel
        if selected:
            return selected
        checked_state = qt_enum(Qt, "CheckState", "Checked")
        checked_ids = [
            str(it.data(0, _ROLE_ID) or "") for it in self._iter_layer_items() if it.checkState(0) == checked_state
        ]
        if checked_ids or not fallback_filtered:
            return checked_ids
        return self.filtered_layer_ids()

    def _update_bulk_controls(self) -> None:
        if self._disposed or is_deleted(self):
            return
        sel = self.selected_layer_ids()
        has_theme = bool(self._selected_theme)
        has_sel = has_theme and bool(sel)
        filtered = self.filtered_layer_ids()
        self.bulk_sel_label.setText(f"{len(sel)} selected")
        for act in (self.bulk_show_act, self.bulk_hide_act, self.bulk_toggle_act, self.bulk_isolate_act):
            act.setEnabled(has_sel)
        self.bulk_invert_act.setEnabled(has_theme and bool(filtered))

        # Style dropdown targets selected layers, else visible layers matching filter
        style_targets = self._style_target_layer_ids(sel)
        styles = self._available_styles_for(style_targets or filtered)
        cur = self.bulk_style_combo.currentText()
        self.bulk_style_combo.blockSignals(True)
        self.bulk_style_combo.clear()
        self.bulk_style_combo.addItems(styles)
        if cur and cur in styles:
            self.bulk_style_combo.setCurrentText(cur)
        self.bulk_style_combo.setEnabled(has_theme and bool(styles))
        self.bulk_style_combo.blockSignals(False)
        self.bulk_apply_style_btn.setEnabled(has_theme and bool(styles) and bool(style_targets))
        self.new_style_btn.setEnabled(bool(style_targets or filtered))
        other_themes = [t for t in theme_model.list_themes(self._project) if t != self._selected_theme]
        self.push_themes_btn.setEnabled(has_sel and bool(other_themes))

    # ------------------------------------------------------------------
    # Layer & named-style tree
    # ------------------------------------------------------------------

    def _record_group_expanded(self, item: QTreeWidgetItem, expanded: bool) -> None:
        if item.data(0, _ROLE_KIND) == "group":
            path = item.data(0, _ROLE_ID)
            if isinstance(path, tuple):
                self._expanded_groups[path] = expanded

    def _restore_scroll(self, value: int) -> None:
        if self._disposed or is_deleted(self) or is_deleted(self.layer_tree):
            return
        vbar = self.layer_tree.verticalScrollBar()
        if vbar is not None and not is_deleted(vbar):
            vbar.setValue(min(value, vbar.maximum()))

    def _schedule_tree_sync(self, *, rebuild: bool) -> None:
        if self._disposed:
            return
        if rebuild:
            self._pending_tree_rebuild = True
        if not is_deleted(self._tree_sync_timer):
            self._tree_sync_timer.start()

    def _flush_tree_sync(self) -> None:
        if self._disposed or is_deleted(self.layer_tree):
            return
        if self._pending_tree_rebuild:
            self._pending_tree_rebuild = False
            self._rebuild_layer_tree()
        else:
            self._sync_group_checkstates()
            self._update_bulk_controls()

    def _make_row_combo(
        self, lyr, entry: theme_model.ThemeLayerEntry, theme_name: str, row: QTreeWidgetItem
    ) -> _NoWheelComboBox:
        combo = _NoWheelComboBox(self.layer_tree)
        self._configure_shrinkable_combo(combo, min_chars=6)
        # Keep focus on layer_tree so Qt's item-view never treats combo focus as ClearAndSelect on one row.
        combo.setFocusPolicy(qt_enum(Qt, "FocusPolicy", "NoFocus"))
        if entry.available_styles:
            for st_name in entry.available_styles:
                combo.addItem(style_icons.style_icon_for_layer(lyr, st_name), st_name)
            if entry.style_name in entry.available_styles:
                combo.setCurrentText(entry.style_name)
            combo.setProperty("_prev_style", combo.currentText())
            combo.insertSeparator(combo.count())
            combo.addItem(_theme_icon("symbologyAdd.svg", "mActionAdd.svg"), "Add Style…", _ADD_STYLE_SENTINEL)
            combo.setEnabled(bool(theme_name))
        else:
            combo.addItem("(none)")
            combo.setEnabled(False)
        combo.currentIndexChanged.connect(
            lambda _idx, c=combo, lid=entry.layer_id, it=row: self._on_style_combo_changed(c, lid, it)
        )
        combo.setContextMenuPolicy(qt_enum(Qt, "ContextMenuPolicy", "CustomContextMenu"))
        combo.customContextMenuRequested.connect(
            lambda cpos, c=combo, it=row, lid=entry.layer_id: self._show_combo_context_menu(c, it, lid, cpos)
        )
        return combo

    def _rebuild_layer_tree(self) -> None:
        if self._disposed or is_deleted(self.layer_tree):
            return
        self._pending_tree_rebuild = False
        if not is_deleted(self._tree_sync_timer):
            self._tree_sync_timer.stop()
        vbar = self.layer_tree.verticalScrollBar()
        scroll_val = vbar.value() if vbar is not None else 0
        was_reloading = self._reloading
        self._reloading = True
        self.layer_tree.blockSignals(True)
        try:
            selected_lids = set(self.selected_layer_ids())
            self._expected_checks.clear()
            self.layer_tree.clear()
            theme_name = self._selected_theme
            entries = theme_model.theme_layer_entries(theme_name, self._project)
            needle = self.filter_edit.text().strip().casefold()
            vis_mode = str(self.filter_vis_combo.currentData() or "all")
            if vis_mode == "visible" and theme_name:
                entries = [e for e in entries if e.visible]
            elif vis_mode == "hidden" and theme_name:
                entries = [e for e in entries if not e.visible]
            if needle:
                entries = [
                    e
                    for e in entries
                    if needle in e.layer_name.casefold()
                    or any(needle in part.casefold() for part in e.group_path)
                    or needle in e.style_name.casefold()
                    or any(needle in st.casefold() for st in e.available_styles)
                ]

            group_nodes: dict[tuple[str, ...], QTreeWidgetItem] = {}
            group_children: dict[tuple[str, ...], list[bool]] = {}
            check_flag = qt_enum(Qt, "ItemFlag", "ItemIsUserCheckable")
            enabled_flag = qt_enum(Qt, "ItemFlag", "ItemIsEnabled")
            selectable_flag = qt_enum(Qt, "ItemFlag", "ItemIsSelectable")
            checked = qt_enum(Qt, "CheckState", "Checked")
            unchecked = qt_enum(Qt, "CheckState", "Unchecked")
            partial = qt_enum(Qt, "CheckState", "PartiallyChecked")

            def ensure_group(path: tuple[str, ...]) -> QTreeWidgetItem | None:
                if not path:
                    return None
                if path in group_nodes:
                    return group_nodes[path]
                parent = ensure_group(path[:-1])
                g_item = QTreeWidgetItem([path[-1], ""])
                g_item.setData(0, _ROLE_KIND, "group")
                g_item.setData(0, _ROLE_ID, path)
                flags = (
                    enabled_flag
                    | selectable_flag
                    | (check_flag if theme_name else qt_enum(Qt, "ItemFlag", "NoItemFlags"))
                )
                g_item.setFlags(flags)
                font = g_item.font(0)
                font.setBold(True)
                g_item.setFont(0, font)
                g_item.setIcon(0, _theme_icon("mIconFolder.svg"))
                if parent is None:
                    self.layer_tree.addTopLevelItem(g_item)
                else:
                    parent.addChild(g_item)
                g_item.setExpanded(self._expanded_groups.get(path, True))
                group_nodes[path] = g_item
                group_children[path] = []
                return g_item

            for entry in entries:
                parent = ensure_group(entry.group_path)
                row = QTreeWidgetItem([entry.layer_name, ""])
                row.setData(0, _ROLE_KIND, "layer")
                row.setData(0, _ROLE_ID, entry.layer_id)
                lyr = self._project.mapLayer(entry.layer_id)
                if lyr is not None:
                    row.setIcon(0, style_icons.style_icon_for_layer(lyr, entry.style_name))
                flags = (
                    enabled_flag
                    | selectable_flag
                    | (check_flag if theme_name else qt_enum(Qt, "ItemFlag", "NoItemFlags"))
                )
                row.setFlags(flags)
                row_state = checked if entry.visible else unchecked
                row.setCheckState(0, row_state)
                if theme_name:
                    self._expected_checks[("layer", entry.layer_id)] = row_state
                if parent is None:
                    self.layer_tree.addTopLevelItem(row)
                else:
                    parent.addChild(row)
                    for depth in range(1, len(entry.group_path) + 1):
                        group_children[entry.group_path[:depth]].append(entry.visible)
                if entry.layer_id in selected_lids:
                    row.setSelected(True)

                self.layer_tree.setItemWidget(row, 1, self._make_row_combo(lyr, entry, theme_name, row))

            if theme_name:
                for path, g_item in group_nodes.items():
                    states = group_children.get(path, [])
                    if states and all(states):
                        g_state = checked
                    elif any(states):
                        g_state = partial
                    else:
                        g_state = unchecked
                    g_item.setCheckState(0, g_state)
                    self._expected_checks[("group", path)] = g_state
        finally:
            self.layer_tree.blockSignals(False)
            self._reloading = was_reloading
        self._restore_scroll(scroll_val)
        QTimer.singleShot(0, lambda v=scroll_val: self._restore_scroll(v))
        self._update_bulk_controls()

    def _on_tree_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._disposed or is_deleted(self) or self._reloading or column != 0 or not self._selected_theme:
            return
        # Ignore DecorationRole/FontRole/ToolTipRole updates and never call item.setData() or
        # tree.clear() synchronously inside QTreeWidgetItem::setData(), or Qt C++ crashes on
        # mutated/freed QTreeWidgetItem state once itemChanged returns.
        kind = item.data(0, _ROLE_KIND)
        ident = item.data(0, _ROLE_ID)
        if kind == "layer":
            key = ("layer", str(ident or ""))
        elif kind == "group" and isinstance(ident, tuple):
            key = ("group", ident)
        else:
            return

        prev_state = self._expected_checks.get(key)
        cur_state = item.checkState(0)
        if prev_state is None or cur_state == prev_state:
            return
        self._expected_checks[key] = cur_state

        checked_val = qt_enum(Qt, "CheckState", "Checked")
        is_on = cur_state == checked_val
        vis_filtered = str(self.filter_vis_combo.currentData() or "all") != "all"

        if kind == "layer":
            lid = str(ident or "")
            selected = self.selected_layer_ids()
            target_lids = selected if (len(selected) > 1 and lid in selected) else [lid]
            style_by_lid: dict[str, str | None] = {}
            for it in self._iter_layer_items():
                it_lid = str(it.data(0, _ROLE_ID) or "")
                if it_lid in target_lids:
                    combo = self.layer_tree.itemWidget(it, 1)
                    style_by_lid[it_lid] = _combo_style_name(combo)
            updates = {tid: (is_on, style_by_lid.get(tid)) for tid in target_lids}
            self._reloading = True
            try:
                theme_model.set_layers_in_theme(self._selected_theme, updates, self._project)
                layout_links.refresh_layouts_for_theme(self._selected_theme, self._project)
            finally:
                self._reloading = False
            self._schedule_tree_sync(rebuild=(len(target_lids) > 1 or vis_filtered))
        elif kind == "group":
            updates = self._collect_group_updates(item, is_on)
            if updates:
                self._reloading = True
                try:
                    theme_model.set_layers_in_theme(self._selected_theme, updates, self._project)
                    layout_links.refresh_layouts_for_theme(self._selected_theme, self._project)
                finally:
                    self._reloading = False
                self._schedule_tree_sync(rebuild=True)

    def _collect_group_updates(
        self, group_item: QTreeWidgetItem, visible: bool
    ) -> dict[str, tuple[bool, str | None]]:
        updates: dict[str, tuple[bool, str | None]] = {}
        for i in range(group_item.childCount()):
            child = group_item.child(i)
            ckind = child.data(0, _ROLE_KIND)
            if ckind == "layer":
                lid = str(child.data(0, _ROLE_ID) or "")
                combo = self.layer_tree.itemWidget(child, 1)
                style_name = _combo_style_name(combo)
                updates[lid] = (visible, style_name)
            elif ckind == "group":
                updates.update(self._collect_group_updates(child, visible))
        return updates

    def _sync_group_checkstates(self) -> None:
        self.layer_tree.blockSignals(True)
        try:
            checked = qt_enum(Qt, "CheckState", "Checked")
            unchecked = qt_enum(Qt, "CheckState", "Unchecked")
            partial = qt_enum(Qt, "CheckState", "PartiallyChecked")

            def walk(item: QTreeWidgetItem) -> list[bool]:
                if item.data(0, _ROLE_KIND) == "layer":
                    return [item.checkState(0) == checked]
                states: list[bool] = []
                for i in range(item.childCount()):
                    states.extend(walk(item.child(i)))
                if item.data(0, _ROLE_KIND) == "group":
                    if states and all(states):
                        g_state = checked
                    elif any(states):
                        g_state = partial
                    else:
                        g_state = unchecked
                    item.setCheckState(0, g_state)
                    path = item.data(0, _ROLE_ID)
                    if isinstance(path, tuple):
                        self._expected_checks[("group", path)] = g_state
                return states

            for i in range(self.layer_tree.topLevelItemCount()):
                walk(self.layer_tree.topLevelItem(i))
        finally:
            self.layer_tree.blockSignals(False)

    def _on_style_combo_changed(self, combo: QComboBox, layer_id: str, item: QTreeWidgetItem) -> None:
        if self._disposed or self._reloading or not self._selected_theme or is_deleted(combo) or is_deleted(item):
            return
        if combo.currentData() == _ADD_STYLE_SENTINEL:
            prev_style = str(combo.property("_prev_style") or "")
            combo.blockSignals(True)
            try:
                if prev_style:
                    combo.setCurrentText(prev_style)
                elif combo.count() > 0:
                    combo.setCurrentIndex(0)
            finally:
                combo.blockSignals(False)
            selected = self.selected_layer_ids()
            targets = selected if (len(selected) > 1 and layer_id in selected) else [layer_id]
            QTimer.singleShot(0, lambda t=targets: self._prompt_add_named_style(targets=t))
            return

        style_name = combo.currentText()
        if not style_name:
            return
        combo.setProperty("_prev_style", style_name)
        checked = qt_enum(Qt, "CheckState", "Checked")
        selected = self.selected_layer_ids()
        multi_selected = len(selected) > 1 and layer_id in selected
        self._reloading = True
        try:
            if multi_selected:
                # Apply chosen named style to every selected layer that supports it
                updates: dict[str, tuple[bool, str | None]] = {}
                for it in self._iter_layer_items():
                    tid = str(it.data(0, _ROLE_ID) or "")
                    if tid not in selected:
                        continue
                    lyr = self._project.mapLayer(tid)
                    mgr = lyr.styleManager() if lyr is not None and hasattr(lyr, "styleManager") else None
                    if mgr is not None and style_name in mgr.styles():
                        updates[tid] = (True, style_name)
                if updates:
                    theme_model.set_layers_in_theme(self._selected_theme, updates, self._project)
            else:
                if item.checkState(0) != checked:
                    self.layer_tree.blockSignals(True)
                    try:
                        item.setCheckState(0, checked)
                    finally:
                        self.layer_tree.blockSignals(False)
                    self._expected_checks[("layer", layer_id)] = checked
                theme_model.set_layer_in_theme(
                    self._selected_theme,
                    layer_id,
                    visible=True,
                    style_name=style_name,
                    project=self._project,
                )
                lyr = self._project.mapLayer(layer_id)
                if lyr is not None:
                    item.setIcon(0, style_icons.style_icon_for_layer(lyr, style_name))
            layout_links.refresh_layouts_for_theme(self._selected_theme, self._project)
        finally:
            self._reloading = False
        vis_filtered = str(self.filter_vis_combo.currentData() or "all") != "all"
        self._schedule_tree_sync(rebuild=(multi_selected or vis_filtered))

    # ------------------------------------------------------------------
    # Bulk visibility & style actions
    # ------------------------------------------------------------------

    def _populate_visibility_menu(self) -> None:
        self.visibility_menu.clear()
        if not self._selected_theme:
            return
        has_sel = bool(self.selected_layer_ids())
        for icon_name, label, slot in (
            ("mActionShowSelectedLayers.svg", "Show Selected", self.show_selected),
            ("mActionHideSelectedLayers.svg", "Hide Selected", self.hide_selected),
            ("mActionToggleSelectedLayers.svg", "Toggle Selected", self.toggle_selected),
            ("mActionHideDeselectedLayers.svg", "Show Only Selected (Isolate)", self.isolate_selected),
        ):
            act = self.visibility_menu.addAction(_theme_icon(icon_name), label, slot)
            act.setEnabled(has_sel)

        self.visibility_menu.addSeparator()
        self.visibility_menu.addAction(
            _theme_icon("mActionShowAllLayers.svg"),
            "Show All (Filtered)",
            lambda: self.set_all_filtered_visible(True),
        )
        self.visibility_menu.addAction(
            _theme_icon("mActionHideAllLayers.svg"),
            "Hide All (Filtered)",
            lambda: self.set_all_filtered_visible(False),
        )
        self.visibility_menu.addAction(
            _theme_icon("mActionInvertSelection.svg"), "Invert Visibility (Filtered)", self.invert_filtered
        )

    def _show_tree_context_menu(self, pos) -> None:
        if self._disposed or not self._selected_theme:
            return
        clicked = self.layer_tree.itemAt(pos)
        clicked_lid = (
            str(clicked.data(0, _ROLE_ID) or "")
            if clicked is not None and clicked.data(0, _ROLE_KIND) == "layer"
            else ""
        )
        self._open_tree_context_menu(self.layer_tree.viewport().mapToGlobal(pos), clicked_layer_id=clicked_lid)

    def _show_combo_context_menu(self, combo: QComboBox, item: QTreeWidgetItem, layer_id: str, pos) -> None:
        if self._disposed or not self._selected_theme or is_deleted(combo) or is_deleted(item):
            return
        if not item.isSelected():
            self.layer_tree.clearSelection()
            item.setSelected(True)
        self._open_tree_context_menu(combo.mapToGlobal(pos), clicked_layer_id=layer_id)

    def _open_tree_context_menu(self, global_pos, *, clicked_layer_id: str = "") -> None:
        if self._disposed or not self._selected_theme:
            return
        menu = QMenu(self)
        sel = self.selected_layer_ids()
        if sel:
            menu.addAction(_theme_icon("mActionShowSelectedLayers.svg"), "Show Selected", self.show_selected)
            menu.addAction(_theme_icon("mActionHideSelectedLayers.svg"), "Hide Selected", self.hide_selected)
            menu.addAction(_theme_icon("mActionToggleSelectedLayers.svg"), "Toggle Selected", self.toggle_selected)
            menu.addAction(
                _theme_icon("mActionHideDeselectedLayers.svg"), "Show Only Selected (Isolate)", self.isolate_selected
            )
            styles = self._available_styles_for(sel)
            if styles:
                style_sub = menu.addMenu("Set Named Style on Selected")
                for st in styles:
                    style_sub.addAction(st, lambda _=False, s=st: self._apply_style_to_layers(sel, s))
            menu.addAction(
                _theme_icon("symbologyAdd.svg", "mActionAdd.svg"),
                "Add Named Style…",
                self._prompt_add_named_style,
            )
            target_lid = clicked_layer_id or sel[0]
            if target_lid:
                prop_act = menu.addAction(
                    _theme_icon("symbologyEdit.svg"),
                    "Edit Style…",
                    lambda _=False, lid=target_lid: self._open_layer_properties(lid),
                )
                prop_act.setEnabled(self.iface is not None and hasattr(self.iface, "showLayerProperties"))
            menu.addSeparator()
        menu.addAction(
            _theme_icon("mActionInvertSelection.svg"), "Invert Visibility (Filtered)", self.invert_filtered
        )
        try:
            exec_compat(menu, global_pos)
        finally:
            menu.deleteLater()

    def show_selected(self) -> None:
        self._set_selected_visible(True)

    def hide_selected(self) -> None:
        self._set_selected_visible(False)

    def _refresh_after_theme_edit(self) -> None:
        if self._selected_theme:
            layout_links.refresh_layouts_for_theme(self._selected_theme, self._project)
        self._rebuild_layer_tree()

    def _set_selected_visible(self, visible: bool) -> None:
        sel = self.selected_layer_ids()
        if not self._selected_theme or not sel:
            return
        updates = {lid: (visible, None) for lid in sel}
        self._reloading = True
        try:
            theme_model.set_layers_in_theme(self._selected_theme, updates, self._project)
            self._refresh_after_theme_edit()
        finally:
            self._reloading = False

    def toggle_selected(self) -> None:
        sel = self.selected_layer_ids()
        if not self._selected_theme or not sel:
            return
        self._reloading = True
        try:
            theme_model.invert_layers_in_theme(self._selected_theme, sel, self._project)
            self._refresh_after_theme_edit()
        finally:
            self._reloading = False

    def isolate_selected(self) -> None:
        """Show only the selected layers in the active theme, hiding all other project layers."""
        sel = set(self.selected_layer_ids())
        if not self._selected_theme or not sel:
            return
        all_entries = theme_model.theme_layer_entries(self._selected_theme, self._project)
        updates = {e.layer_id: (e.layer_id in sel, None) for e in all_entries}
        self._reloading = True
        try:
            theme_model.set_layers_in_theme(self._selected_theme, updates, self._project)
            self._refresh_after_theme_edit()
        finally:
            self._reloading = False

    def set_all_filtered_visible(self, visible: bool) -> None:
        lids = self.filtered_layer_ids()
        if not self._selected_theme or not lids:
            return
        updates = {lid: (visible, None) for lid in lids}
        self._reloading = True
        try:
            theme_model.set_layers_in_theme(self._selected_theme, updates, self._project)
            self._refresh_after_theme_edit()
        finally:
            self._reloading = False

    def invert_filtered(self) -> None:
        """Invert visibility of all currently filtered layers in the selected theme."""
        lids = self.filtered_layer_ids()
        if not self._selected_theme or not lids:
            return
        self._reloading = True
        try:
            theme_model.invert_layers_in_theme(self._selected_theme, lids, self._project)
            self._refresh_after_theme_edit()
        finally:
            self._reloading = False

    def _apply_style_to_layers(self, layer_ids: list[str], style_name: str) -> None:
        if not self._selected_theme or not layer_ids or not style_name:
            return
        self._reloading = True
        try:
            if theme_model.bulk_set_style(self._selected_theme, layer_ids, style_name, project=self._project):
                self._refresh_after_theme_edit()
        finally:
            self._reloading = False

    def _bulk_apply_style(self) -> None:
        style_name = self.bulk_style_combo.currentText()
        if not style_name or not self._selected_theme:
            return
        self._apply_style_to_layers(self._style_target_layer_ids(), style_name)

    def _add_named_style_to_selection(self, layer_ids: list[str], style_name: str) -> list[str]:
        """Add `style_name` offline to `layer_ids` and assign it in the active theme."""
        clean = style_name.strip()
        if not clean or not layer_ids:
            return []
        source_by_lid: dict[str, str] = {}
        for it in self._iter_layer_items():
            lid = str(it.data(0, _ROLE_ID) or "")
            if lid in layer_ids:
                combo = self.layer_tree.itemWidget(it, 1)
                st = _combo_style_name(combo)
                if st:
                    source_by_lid[lid] = st
        self._reloading = True
        try:
            added = theme_model.add_named_style_to_layers(
                layer_ids, clean, source_by_lid=source_by_lid, project=self._project
            )
            if self._selected_theme:
                theme_model.bulk_set_style(self._selected_theme, layer_ids, clean, project=self._project)
            self._refresh_after_theme_edit()
        finally:
            self._reloading = False
        return added

    def _prompt_add_named_style(self, _checked: bool = False, *, targets: list[str] | None = None) -> None:
        if self._disposed or is_deleted(self):
            return
        if targets is None:
            targets = self._style_target_layer_ids(fallback_filtered=True)
        if not targets:
            return
        name, ok = QInputDialog.getText(
            self,
            "Add Named Style",
            f"New named style for {len(targets)} layer(s):",
        )
        if ok and name.strip():
            self._add_named_style_to_selection(targets, name.strip())

    def _theme_style_for_layer(self, layer_id: str) -> str:
        for it in self._iter_layer_items():
            if str(it.data(0, _ROLE_ID) or "") == layer_id:
                combo = self.layer_tree.itemWidget(it, 1)
                st = _combo_style_name(combo)
                if st:
                    return st
        if self._selected_theme:
            for e in theme_model.theme_layer_entries(self._selected_theme, self._project):
                if e.layer_id == layer_id:
                    return e.style_name
        return ""

    def _on_tree_item_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if self._disposed or column != 0 or item is None or item.data(0, _ROLE_KIND) != "layer":
            return
        lid = str(item.data(0, _ROLE_ID) or "")
        if lid:
            QTimer.singleShot(0, lambda layer_id=lid: self._open_layer_properties(layer_id))

    def _open_layer_properties(self, layer_id: str) -> None:
        """Open Layer Properties with the theme's named style pre-selected, restoring canvas afterward."""
        if self._disposed or is_deleted(self) or self.iface is None or not hasattr(self.iface, "showLayerProperties"):
            return
        lyr = self._project.mapLayer(layer_id)
        if lyr is None:
            return

        mgr = lyr.styleManager() if hasattr(lyr, "styleManager") else None
        prev_style = mgr.currentStyle() if mgr is not None else ""
        theme_style = self._theme_style_for_layer(layer_id)
        switched = False

        if mgr is not None and theme_style and theme_style != prev_style and theme_style in mgr.styles():
            self._reloading = True
            try:
                switched = bool(mgr.setCurrentStyle(theme_style))
            finally:
                self._reloading = False

        try:
            self.iface.showLayerProperties(lyr, "mOptsPage_Style")
        finally:
            if not is_deleted(lyr):
                mgr2 = lyr.styleManager() if hasattr(lyr, "styleManager") else None
                if switched and mgr2 is not None and prev_style and prev_style in mgr2.styles():
                    self._reloading = True
                    try:
                        mgr2.setCurrentStyle(prev_style)
                    finally:
                        self._reloading = False

        if self._disposed or is_deleted(self):
            return
        if self._selected_theme:
            layout_links.refresh_layouts_for_theme(self._selected_theme, self._project)
        self.reload_all()

    def _push_selection_to_themes(self) -> None:
        sel = self.selected_layer_ids()
        if not self._selected_theme or not sel:
            return
        others = [t for t in theme_model.list_themes(self._project) if t != self._selected_theme]
        if not others:
            return

        dlg = QDialog(self)
        try:
            dlg.setWindowTitle("Copy Selection to Themes")
            v = QVBoxLayout(dlg)
            v.addWidget(QLabel(f"Copy {len(sel)} selected layer(s) from '{self._selected_theme}' to:"))
            lst = QListWidget(dlg)
            check_flag = qt_enum(Qt, "ItemFlag", "ItemIsUserCheckable")
            enabled_flag = qt_enum(Qt, "ItemFlag", "ItemIsEnabled")
            unchecked = qt_enum(Qt, "CheckState", "Unchecked")
            checked = qt_enum(Qt, "CheckState", "Checked")
            for t in others:
                it = QListWidgetItem(t, lst)
                it.setFlags(enabled_flag | check_flag)
                it.setCheckState(unchecked)
            v.addWidget(lst)
            ok_cancel = qt_enum(QDialogButtonBox, "StandardButton", "Ok") | qt_enum(
                QDialogButtonBox, "StandardButton", "Cancel"
            )
            btns = QDialogButtonBox(ok_cancel, dlg)
            btns.accepted.connect(dlg.accept)
            btns.rejected.connect(dlg.reject)
            v.addWidget(btns)

            accepted = qt_enum(QDialog, "DialogCode", "Accepted")
            if exec_compat(dlg) != accepted:
                return
            targets = [lst.item(i).text() for i in range(lst.count()) if lst.item(i).checkState() == checked]
        finally:
            dlg.deleteLater()
        if targets and theme_model.push_layers_to_themes(self._selected_theme, targets, sel, self._project):
            self._reloading = True
            try:
                for t in targets:
                    layout_links.refresh_layouts_for_theme(t, self._project)
                self._rebuild_layouts_list()
            finally:
                self._reloading = False

    # ------------------------------------------------------------------
    # Layouts cross-reference
    # ------------------------------------------------------------------

    def _rebuild_layouts_list(self) -> None:
        if self._disposed or is_deleted(self.layouts_list):
            return
        self.layouts_list.clear()
        bindings = layout_links.layouts_using_theme(self._selected_theme, self._project)
        self.layouts_group.setTitle(f"Used in Layouts ({len(bindings)})")
        if not bindings:
            empty = QListWidgetItem("Not assigned to any Print Layout map frame")
            empty.setFlags(qt_enum(Qt, "ItemFlag", "NoItemFlags"))
            self.layouts_list.addItem(empty)
            return
        for b in bindings:
            li = QListWidgetItem(f"{b.layout_name}  ›  {b.map_label}")
            li.setIcon(_theme_icon("mIconLayout.svg"))
            li.setData(_ROLE_KIND, b.layout_name)
            li.setData(_ROLE_ID, b.map_uuid)
            self.layouts_list.addItem(li)

    def _on_layout_item_activated(self, item: QListWidgetItem) -> None:
        layout_name = item.data(_ROLE_KIND)
        map_uuid = item.data(_ROLE_ID)
        if not layout_name or not map_uuid:
            return
        layout = self._project.layoutManager().layoutByName(str(layout_name))
        if layout is None:
            return
        map_item = layout.itemByUuid(str(map_uuid))
        if self.mode == "layout" and self._layout is layout and map_item is not None:
            layout.setSelectedItem(map_item)
            self._sync_from_selected_layout_item()
            return
        if self.iface is not None and hasattr(self.iface, "openLayoutDesigner"):
            designer = self.iface.openLayoutDesigner(layout)
            if designer is not None and map_item is not None:
                designer.layout().setSelectedItem(map_item)

    def _assign_to_layout_map(self) -> None:
        if not self._selected_theme:
            return
        bindings = layout_links.list_layout_bindings(self._project)
        if not bindings:
            return
        labels = [f"{b.layout_name} › {b.map_label}" for b in bindings]
        choice, ok = QInputDialog.getItem(
            self,
            "Assign Theme to Layout Map",
            f"Bind map frame to theme '{self._selected_theme}':",
            labels,
            0,
            False,
        )
        if ok and choice in labels:
            b = bindings[labels.index(choice)]
            layout_links.assign_theme_to_map(b.layout_name, b.map_uuid, self._selected_theme, self._project)
            self._rebuild_layouts_list()

    # ------------------------------------------------------------------
    # Theme CRUD & Apply
    # ------------------------------------------------------------------

    def _ask_new_name(self, title: str, label: str, initial: str = "") -> str | None:
        name, ok = QInputDialog.getText(self, title, label, text=initial)
        if not ok:
            return None
        name = name.strip()
        if not name:
            return None
        if self._project.mapThemeCollection().hasMapTheme(name):
            QMessageBox.warning(self, title, f"A Map Theme named '{name}' already exists.")
            return None
        return name

    def _create_theme(self, blank: bool = False) -> None:
        title = "New Blank Map Theme" if blank else "New Map Theme from Canvas"
        name = self._ask_new_name(title, "Theme name:")
        if not name:
            return
        model = self._canvas_tree_model()
        self._reloading = True
        try:
            ok = (
                theme_model.create_blank_theme(name, self._project)
                if blank
                else theme_model.create_theme_from_canvas(name, self._project, model=model)
            )
        finally:
            self._reloading = False
        if ok:
            self._selected_theme = name
            self.reload_all()

    def _create_theme_for_active_map(self) -> None:
        if self.map_combo is None:
            return
        item = self.map_combo.currentItem()
        if not isinstance(item, QgsLayoutItemMap):
            return
        name = self._ask_new_name("New Map Theme", "Theme name for this map frame:")
        if not name:
            return
        self._reloading = True
        try:
            ok = theme_model.create_theme_from_canvas(name, self._project, model=self._canvas_tree_model())
            if ok:
                layout_links.assign_theme_to_map_item(item, name)
        finally:
            self._reloading = False
        if ok:
            self._selected_theme = name
            self.reload_all()

    def _duplicate_theme(self) -> None:
        src = self._selected_theme
        if not src:
            return
        name = self._ask_new_name("Duplicate Map Theme", "New theme name:", f"{src} Copy")
        if not name:
            return
        self._reloading = True
        try:
            ok = theme_model.duplicate_theme(src, name, self._project)
        finally:
            self._reloading = False
        if ok:
            self._selected_theme = name
            self.reload_all()

    def _rename_theme(self) -> None:
        old = self._selected_theme
        if not old:
            return
        new = self._ask_new_name("Rename Map Theme", "New name:", old)
        if not new:
            return
        self._reloading = True
        try:
            ok = theme_model.rename_theme(old, new, self._project)
            if ok:
                layout_links.rename_theme_in_layouts(old, new, self._project)
        finally:
            self._reloading = False
        if ok:
            self._selected_theme = new
            self.reload_all()

    def _delete_theme(self) -> None:
        name = self._selected_theme
        if not name:
            return
        used = layout_links.layouts_using_theme(name, self._project)
        msg = f"Delete Map Theme '{name}'?"
        if used:
            msg += f"\n\nNote: {len(used)} Print Layout map frame(s) currently reference this theme."
        yes = qt_enum(QMessageBox, "StandardButton", "Yes")
        no = qt_enum(QMessageBox, "StandardButton", "No")
        if QMessageBox.question(self, "Delete Map Theme", msg, yes | no, no) != yes:
            return
        self._reloading = True
        try:
            ok = theme_model.delete_theme(name, self._project)
        finally:
            self._reloading = False
        if ok:
            self._selected_theme = ""
            self.reload_all()

    def _canvas_tree_model(self):
        view = self.iface.layerTreeView() if self.iface is not None and hasattr(self.iface, "layerTreeView") else None
        return view.layerTreeModel() if view is not None and hasattr(view, "layerTreeModel") else None

    def _apply_to_canvas(self) -> None:
        if not self._selected_theme:
            return
        theme_model.apply_theme_to_canvas(self._selected_theme, self._project, model=self._canvas_tree_model())
