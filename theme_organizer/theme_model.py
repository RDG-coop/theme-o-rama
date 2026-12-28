"""Pure PyQGIS Map Theme reading and editing without mutating the main map canvas."""

from __future__ import annotations

from dataclasses import dataclass

from qgis.core import QgsLayerTreeGroup, QgsLayerTreeLayer, QgsLayerTreeModel, QgsMapThemeCollection, QgsProject


@dataclass(frozen=True)
class ThemeLayerEntry:
    """Layer membership, tree path, and named style inside a single Map Theme."""

    layer_id: str
    layer_name: str
    group_path: tuple[str, ...]
    visible: bool
    style_name: str
    available_styles: tuple[str, ...]


def list_themes(project: QgsProject | None = None) -> list[str]:
    """Return sorted Map Theme names in `project`."""
    qp = project or QgsProject.instance()
    return sorted(qp.mapThemeCollection().mapThemes(), key=str.casefold)


def _walk_layers(node, path: tuple[str, ...], out: list[tuple[tuple[str, ...], object]]) -> None:
    for child in node.children():
        if isinstance(child, QgsLayerTreeGroup):
            _walk_layers(child, path + (child.name(),), out)
        elif isinstance(child, QgsLayerTreeLayer):
            lyr = child.layer()
            if lyr is not None:
                out.append((path, lyr))


def theme_layer_entries(theme_name: str, project: QgsProject | None = None) -> list[ThemeLayerEntry]:
    """Inspect all layers in `project` with their visual group path, theme visibility, and named style."""
    qp = project or QgsProject.instance()
    themes = qp.mapThemeCollection()
    by_lid: dict[str, str] = {}
    if theme_name and themes.hasMapTheme(theme_name):
        rec = themes.mapThemeState(theme_name)
        for lr in rec.layerRecords():
            lyr = lr.layer()
            if lyr is None:
                continue
            style = lr.currentStyle if lr.usingCurrentStyle and lr.currentStyle else ""
            by_lid[lyr.id()] = style

    ordered: list[tuple[tuple[str, ...], object]] = []
    _walk_layers(qp.layerTreeRoot(), (), ordered)

    entries: list[ThemeLayerEntry] = []
    for path, lyr in ordered:
        lid = lyr.id()
        mgr = lyr.styleManager() if hasattr(lyr, "styleManager") else None
        avail = tuple(mgr.styles()) if mgr is not None else ()
        cur = mgr.currentStyle() if mgr is not None else ""
        saved = by_lid.get(lid, "")
        active = saved if (saved and (not avail or saved in avail)) else (cur or (avail[0] if avail else ""))
        entries.append(
            ThemeLayerEntry(
                layer_id=lid,
                layer_name=lyr.name(),
                group_path=path,
                visible=lid in by_lid,
                style_name=active,
                available_styles=avail,
            )
        )
    return entries


def _sync_record_group_state(
    src: QgsMapThemeCollection.MapThemeRecord,
    dst: QgsMapThemeCollection.MapThemeRecord,
    project: QgsProject,
) -> bool:
    """Keep group check/expand metadata synced with visible layers in `dst`.

    Returns True when `checkedGroupNodes()` changed relative to `src`.
    """
    group_changed = False
    if src.hasCheckedStateInfo():
        visible_lids = {
            lr.layer().id() for lr in dst.layerRecords() if lr.layer() is not None
        }
        old_checked = set(src.checkedGroupNodes())
        new_checked: set[str] = set()

        def walk_groups(node: QgsLayerTreeGroup, path: tuple[str, ...]) -> tuple[bool, bool]:
            has_any = False
            has_vis = False
            for child in node.children():
                if isinstance(child, QgsLayerTreeGroup):
                    c_any, c_vis = walk_groups(child, path + (child.name(),))
                    has_any = has_any or c_any
                    has_vis = has_vis or c_vis
                elif isinstance(child, QgsLayerTreeLayer):
                    lyr = child.layer()
                    if lyr is not None:
                        has_any = True
                        if lyr.id() in visible_lids:
                            has_vis = True
            if path:
                group_key = "/".join(path)
                if has_vis or (not has_any and group_key in old_checked):
                    new_checked.add(group_key)
            return has_any, has_vis

        walk_groups(project.layerTreeRoot(), ())
        group_changed = new_checked != old_checked
        dst.setHasCheckedStateInfo(True)
        dst.setCheckedGroupNodes(new_checked)
    if src.hasExpandedStateInfo():
        dst.setHasExpandedStateInfo(True)
        dst.setExpandedGroupNodes(src.expandedGroupNodes())
    return group_changed


def set_layer_in_theme(
    theme_name: str,
    layer_id: str,
    *,
    visible: bool | None = None,
    style_name: str | None = None,
    project: QgsProject | None = None,
) -> bool:
    """Update one layer's visibility and/or named style inside `theme_name` without loading it on canvas."""
    qp = project or QgsProject.instance()
    themes = qp.mapThemeCollection()
    if not theme_name or not themes.hasMapTheme(theme_name):
        return False
    lyr = qp.mapLayer(layer_id)
    if lyr is None:
        return False

    old = themes.mapThemeState(theme_name)
    records = list(old.layerRecords())
    idx = next((i for i, lr in enumerate(records) if lr.layer() and lr.layer().id() == layer_id), None)

    if visible is False:
        if idx is None:
            return False
        del records[idx]
    else:
        if idx is None:
            if visible is not True:
                return False
            lr = QgsMapThemeCollection.MapThemeLayerRecord(lyr)
            records.append(lr)
        else:
            lr = records[idx]
        chosen = style_name
        if not chosen and hasattr(lyr, "styleManager") and lyr.styleManager() is not None:
            chosen = lyr.styleManager().currentStyle()
        if chosen:
            lr.usingCurrentStyle = True
            lr.currentStyle = chosen

    updated = QgsMapThemeCollection.MapThemeRecord()
    updated.setLayerRecords(records)
    _sync_record_group_state(old, updated, qp)
    themes.update(theme_name, updated)
    return True


def set_layers_in_theme(
    theme_name: str,
    updates: dict[str, tuple[bool, str | None]],
    project: QgsProject | None = None,
) -> int:
    """Batch update `{layer_id: (visible, style_name)}` in `theme_name` with a single collection update."""
    qp = project or QgsProject.instance()
    themes = qp.mapThemeCollection()
    if not theme_name or not themes.hasMapTheme(theme_name) or not updates:
        return 0

    old = themes.mapThemeState(theme_name)
    by_lid: dict[str, QgsMapThemeCollection.MapThemeLayerRecord] = {}
    ordered_lids: list[str] = []
    for lr in old.layerRecords():
        lyr = lr.layer()
        if lyr is None:
            continue
        lid = lyr.id()
        by_lid[lid] = lr
        ordered_lids.append(lid)

    changed = 0
    for lid, (vis, style_name) in updates.items():
        lyr = qp.mapLayer(lid)
        if lyr is None:
            continue
        if not vis:
            if lid in by_lid:
                del by_lid[lid]
                ordered_lids = [x for x in ordered_lids if x != lid]
                changed += 1
        else:
            row_changed = False
            lr = by_lid.get(lid)
            if lr is None:
                lr = QgsMapThemeCollection.MapThemeLayerRecord(lyr)
                by_lid[lid] = lr
                ordered_lids.append(lid)
                row_changed = True
            chosen = style_name
            if not chosen and hasattr(lyr, "styleManager") and lyr.styleManager() is not None:
                chosen = lyr.styleManager().currentStyle()
            if chosen and (not lr.usingCurrentStyle or lr.currentStyle != chosen):
                lr.usingCurrentStyle = True
                lr.currentStyle = chosen
                row_changed = True
            if row_changed:
                changed += 1

    rec = QgsMapThemeCollection.MapThemeRecord()
    rec.setLayerRecords([by_lid[lid] for lid in ordered_lids if lid in by_lid])
    group_changed = _sync_record_group_state(old, rec, qp)
    if changed or group_changed:
        themes.update(theme_name, rec)
        return changed if changed else 1
    return 0


def invert_layers_in_theme(
    theme_name: str,
    layer_ids: list[str] | tuple[str, ...] | set[str],
    project: QgsProject | None = None,
) -> int:
    """Invert visibility of `layer_ids` inside `theme_name` without touching the canvas."""
    qp = project or QgsProject.instance()
    themes = qp.mapThemeCollection()
    if not theme_name or not themes.hasMapTheme(theme_name) or not layer_ids:
        return 0
    old = themes.mapThemeState(theme_name)
    visible_now = {lr.layer().id() for lr in old.layerRecords() if lr.layer() is not None}
    updates = {lid: (lid not in visible_now, None) for lid in layer_ids}
    return set_layers_in_theme(theme_name, updates, qp)


def bulk_set_style(
    theme_name: str,
    layer_ids: list[str] | tuple[str, ...] | set[str],
    style_name: str,
    *,
    enable_if_hidden: bool = True,
    project: QgsProject | None = None,
) -> int:
    """Assign `style_name` to every layer in `layer_ids` that defines that style inside `theme_name`."""
    qp = project or QgsProject.instance()
    themes = qp.mapThemeCollection()
    if not theme_name or not themes.hasMapTheme(theme_name) or not layer_ids or not style_name:
        return 0
    old = themes.mapThemeState(theme_name)
    visible_now = {lr.layer().id() for lr in old.layerRecords() if lr.layer() is not None}
    updates: dict[str, tuple[bool, str | None]] = {}
    for lid in layer_ids:
        lyr = qp.mapLayer(lid)
        if lyr is None or not hasattr(lyr, "styleManager") or lyr.styleManager() is None:
            continue
        if style_name not in lyr.styleManager().styles():
            continue
        if not enable_if_hidden and lid not in visible_now:
            continue
        updates[lid] = (True, style_name)
    return set_layers_in_theme(theme_name, updates, qp)


def push_layers_to_themes(
    source_theme: str,
    target_themes: list[str] | tuple[str, ...],
    layer_ids: list[str] | tuple[str, ...] | set[str],
    project: QgsProject | None = None,
) -> int:
    """Copy visibility and named styles of `layer_ids` from `source_theme` to each target theme."""
    qp = project or QgsProject.instance()
    themes = qp.mapThemeCollection()
    if not source_theme or not themes.hasMapTheme(source_theme) or not layer_ids:
        return 0
    src_entries = {e.layer_id: e for e in theme_layer_entries(source_theme, qp)}
    updates = {
        lid: (src_entries[lid].visible, src_entries[lid].style_name or None)
        for lid in layer_ids
        if lid in src_entries
    }
    if not updates:
        return 0
    touched = 0
    for target in target_themes:
        if target and target != source_theme and themes.hasMapTheme(target):
            if set_layers_in_theme(target, updates, qp):
                touched += 1
    return touched


def create_theme_from_canvas(
    theme_name: str,
    project: QgsProject | None = None,
    *,
    model: QgsLayerTreeModel | None = None,
) -> bool:
    """Create a new Map Theme from the current canvas state."""
    qp = project or QgsProject.instance()
    themes = qp.mapThemeCollection()
    if not theme_name or themes.hasMapTheme(theme_name):
        return False
    root = qp.layerTreeRoot()
    tree_model = QgsLayerTreeModel(root) if model is None else model
    rec = themes.createThemeFromCurrentState(root, tree_model)
    themes.insert(theme_name, rec)
    return bool(themes.hasMapTheme(theme_name))


def create_blank_theme(theme_name: str, project: QgsProject | None = None) -> bool:
    """Create an empty Map Theme with zero visible layers (useful for building overlays cleanly)."""
    qp = project or QgsProject.instance()
    themes = qp.mapThemeCollection()
    if not theme_name or themes.hasMapTheme(theme_name):
        return False
    rec = QgsMapThemeCollection.MapThemeRecord()
    themes.insert(theme_name, rec)
    return bool(themes.hasMapTheme(theme_name))


def duplicate_theme(source_name: str, target_name: str, project: QgsProject | None = None) -> bool:
    """Copy `source_name` to `target_name` without modifying the canvas."""
    qp = project or QgsProject.instance()
    themes = qp.mapThemeCollection()
    if not themes.hasMapTheme(source_name) or not target_name or themes.hasMapTheme(target_name):
        return False
    src = themes.mapThemeState(source_name)
    copy = QgsMapThemeCollection.MapThemeRecord()
    copy.setLayerRecords(list(src.layerRecords()))
    _sync_record_group_state(src, copy, qp)
    themes.insert(target_name, copy)
    return bool(themes.hasMapTheme(target_name))


def rename_theme(old_name: str, new_name: str, project: QgsProject | None = None) -> bool:
    """Rename a Map Theme cleanly."""
    qp = project or QgsProject.instance()
    themes = qp.mapThemeCollection()
    if not themes.hasMapTheme(old_name) or not new_name or themes.hasMapTheme(new_name):
        return False
    return bool(themes.renameMapTheme(old_name, new_name))


def delete_theme(theme_name: str, project: QgsProject | None = None) -> bool:
    """Remove `theme_name` from `project`."""
    qp = project or QgsProject.instance()
    themes = qp.mapThemeCollection()
    if not themes.hasMapTheme(theme_name):
        return False
    themes.removeMapTheme(theme_name)
    return True


def add_named_style_to_layers(
    layer_ids: list[str] | tuple[str, ...] | set[str],
    style_name: str,
    *,
    source_by_lid: dict[str, str] | None = None,
    project: QgsProject | None = None,
) -> list[str]:
    """Add `style_name` to each layer's `styleManager()` offline without changing `currentStyle()`.

    Clones the style named in `source_by_lid[lid]` (or the layer's current style if omitted).
    Returns the list of layer IDs where `style_name` was newly added.
    """
    qp = project or QgsProject.instance()
    clean = style_name.strip()
    if not clean or not layer_ids:
        return []
    added: list[str] = []
    for lid in layer_ids:
        lyr = qp.mapLayer(lid)
        mgr = lyr.styleManager() if lyr is not None and hasattr(lyr, "styleManager") else None
        if mgr is None or clean in mgr.styles():
            continue
        src_name = (source_by_lid or {}).get(lid) or mgr.currentStyle()
        src = mgr.style(src_name) if src_name and src_name in mgr.styles() else None
        ok = mgr.addStyle(clean, src) if src is not None else mgr.addStyleFromLayer(clean)
        if ok:
            added.append(lid)
    return added


def apply_theme_to_canvas(
    theme_name: str,
    project: QgsProject | None = None,
    *,
    model: QgsLayerTreeModel | None = None,
) -> bool:
    """Explicitly apply `theme_name` onto the main project layer tree and layer styles."""
    qp = project or QgsProject.instance()
    themes = qp.mapThemeCollection()
    if not theme_name or not themes.hasMapTheme(theme_name):
        return False
    root = qp.layerTreeRoot()
    tree_model = QgsLayerTreeModel(root) if model is None else model
    themes.applyTheme(theme_name, root, tree_model)
    return True
