"""Inspect and update Print Layout map items linked to QGIS Map Themes."""

from __future__ import annotations

from dataclasses import dataclass

from qgis.core import QgsLayoutItemMap, QgsProject


@dataclass(frozen=True)
class LayoutMapBinding:
    """One Print Layout map frame and the Map Theme it follows (if any)."""

    layout_name: str
    map_uuid: str
    map_label: str
    theme_name: str
    follows_theme: bool


def map_theme_for_item(item) -> str:
    """Return the theme name followed by `item`, or '' if it does not follow a theme."""
    if not isinstance(item, QgsLayoutItemMap):
        return ""
    if not item.followVisibilityPreset():
        return ""
    return item.followVisibilityPresetName() or ""


def list_layout_bindings(project: QgsProject | None = None) -> list[LayoutMapBinding]:
    """Return all `QgsLayoutItemMap` items across all Print Layouts in `project`."""
    qp = project or QgsProject.instance()
    mgr = qp.layoutManager()
    out: list[LayoutMapBinding] = []
    for layout in mgr.printLayouts():
        for item in layout.items():
            if not isinstance(item, QgsLayoutItemMap):
                continue
            follows = bool(item.followVisibilityPreset())
            theme = item.followVisibilityPresetName() if follows else ""
            out.append(
                LayoutMapBinding(
                    layout_name=layout.name(),
                    map_uuid=item.uuid(),
                    map_label=item.displayName(),
                    theme_name=theme or "",
                    follows_theme=follows,
                )
            )
    return out


def layouts_using_theme(theme_name: str, project: QgsProject | None = None) -> list[LayoutMapBinding]:
    """Return all Print Layout map frames currently bound to `theme_name`."""
    if not theme_name:
        return []
    return [b for b in list_layout_bindings(project) if b.follows_theme and b.theme_name == theme_name]


def assign_theme_to_map_item(item, theme_name: str) -> bool:
    """Bind a `QgsLayoutItemMap` directly to `theme_name` (or clear if empty) and refresh it."""
    if not isinstance(item, QgsLayoutItemMap):
        return False
    if theme_name:
        item.setFollowVisibilityPreset(True)
        item.setFollowVisibilityPresetName(theme_name)
    else:
        item.setFollowVisibilityPreset(False)
        item.setFollowVisibilityPresetName("")
    item.refresh()
    layout = item.layout()
    if layout is not None:
        layout.refresh()
    return True


def assign_theme_to_map(
    layout_name: str,
    map_uuid: str,
    theme_name: str,
    project: QgsProject | None = None,
) -> bool:
    """Bind a Print Layout map frame by name/UUID to `theme_name` and refresh."""
    qp = project or QgsProject.instance()
    layout = qp.layoutManager().layoutByName(layout_name)
    if layout is None:
        return False
    item = layout.itemByUuid(map_uuid)
    return assign_theme_to_map_item(item, theme_name)


def refresh_layouts_for_theme(theme_name: str, project: QgsProject | None = None) -> int:
    """Refresh all Print Layout map frames bound to `theme_name` and return how many refreshed."""
    if not theme_name:
        return 0
    qp = project or QgsProject.instance()
    count = 0
    for layout in qp.layoutManager().printLayouts():
        touched = False
        for item in layout.items():
            if isinstance(item, QgsLayoutItemMap) and item.followVisibilityPreset():
                if item.followVisibilityPresetName() == theme_name:
                    item.refresh()
                    count += 1
                    touched = True
        if touched:
            layout.refresh()
    return count


def rename_theme_in_layouts(old_name: str, new_name: str, project: QgsProject | None = None) -> int:
    """Update Print Layout map frames pointing to `old_name` after a theme rename."""
    if not old_name or not new_name or old_name == new_name:
        return 0
    qp = project or QgsProject.instance()
    updated = 0
    for layout in qp.layoutManager().printLayouts():
        touched = False
        for item in layout.items():
            if isinstance(item, QgsLayoutItemMap) and item.followVisibilityPreset():
                if item.followVisibilityPresetName() == old_name:
                    item.setFollowVisibilityPresetName(new_name)
                    item.refresh()
                    updated += 1
                    touched = True
        if touched:
            layout.refresh()
    return updated
