# Theme Organizer — Architecture & UX Sketch

## 1. Core Workflow

QGIS native Map Themes bind **layer visibility** + **named layer style** (`currentStyle`), and Print Layout map frames bind to a theme via `QgsLayoutItemMap.followVisibilityPresetName()`. However, native QGIS has no place to:
1. Edit a theme's layers and named styles without overwriting the current map canvas.
2. See which Print Layout map items use a theme.
3. Adjust a theme's layers/styles while working inside the Print Layout Designer.

**Theme Organizer** solves these three workflows using standard `QgsMapThemeCollection` and `QgsLayoutManager` APIs—so it works on any QGIS project (and pairs cleanly with Ridge projects).

---

## 2. UI Layout Sketch

The same `ThemeOrganizerWidget` works in **two places**:
1. **Main QGIS Window** (`QgsDockWidget` on right/left dock area).
2. **Print Layout Designer** (`QgsDockWidget` attached via `iface.layoutDesignerOpened`, automatically tracking the active `QgsLayoutItemMap` selected in that designer).

```
+-------------------------------------------------------------------+
| Theme: [ Ridge: Proposed        v ] [+] [Dup] [Ren] [Del] [Apply] |
| Filter: [ search layers...        ] [ All Layers              v ] |
+-------------------------------------------------------------------+
| Layer / Group                  | Named Style                      |
|--------------------------------|----------------------------------|
| v Layout phases / Proposed     |                                  |
|     [x] Contours (finished)    | [ Ridge Default              v ] |
|     [x] Finished Ground        | [ Ridge Overlay              v ] |
|     [ ] Planting               | [ Ridge Default              v ] |
| v Site Context                 |                                  |
|     [x] Parcels                | [ Dashed Gray                v ] |
+-------------------------------------------------------------------+
| 0 selected          [Show] [Hide] [Toggle] [Isolate] [Inv] [Vis v]|
| > Bulk Edit (Style + Apply Style + New Style... + To Themes...)     |
+-------------------------------------------------------------------+
| v Used in Layouts (2 map frames)                                  |
|   - Phasing Sheet  > Map 1 (Existing)       [Double-click open]   |
|   - Phasing Sheet  > Map 2 (Proposed)                             |
+-------------------------------------------------------------------+
```

### Interaction rules
- **Editing never alters the main canvas** unless the user explicitly clicks **Apply to Map Canvas**.
- Toggling `[x] On` or changing **Named Style** immediately writes an updated `QgsMapThemeCollection.MapThemeRecord` via `themes.update(theme_name, rec)` (or batches via Apply if preferred) and refreshes every `QgsLayoutItemMap` bound to that theme across open layouts.
- **Layer groups** in the table are purely organizational headers (with optional click-header to toggle all child layers on/off in that theme)—no separate group visibility state or partial-theme complexity.
- **Inside Print Layout Designer**:
  - Selecting a `QgsLayoutItemMap` on the page auto-selects its assigned theme in the widget (or offers a quick dropdown to assign/create a theme for that map frame).
  - Editing layer checks or styles updates the map item preview immediately in the designer window.

---

## 3. Module Architecture

Keep PyQGIS theme & layout logic decoupled from Qt widgets so the model layer can be tested headlessly:

| Module | Responsibility |
| :--- | :--- |
| `theme_organizer/qt_compat.py` | Dual PyQt5 (QGIS 3.34+) / PyQt6 (QGIS 4.x) shims (`QAction`, `exec_compat`, `qt_enum`). |
| `theme_organizer/theme_model.py` | Pure `QgsMapThemeCollection` CRUD: read theme entries (`layer_id -> (visible, style)`), toggle layer visibility, set `currentStyle`, create/duplicate/rename/delete themes without touching canvas state. |
| `theme_organizer/layout_links.py` | Scan `QgsProject.instance().layoutManager().printLayouts()` for `QgsLayoutItemMap` bindings, reassign a map item's theme, and trigger `item.refresh()` on affected layouts. |
| `theme_organizer/style_icons.py` | Render Layers-panel-style symbology preview icons (`QgsSymbolLayerUtils.symbolPreviewPixmap`, multi-rule 2x2 grids, raster color gradients, opacity) for any named style without mutating the canvas. |
| `theme_organizer/theme_widget.py` | `ThemeOrganizerWidget(QWidget)` + layer/style tree widget shared by both the main window dock and each Layout Designer dock. |
| `theme_organizer/plugin.py` | Plugin entry (`initGui` / `unload`), `iface.layoutDesignerOpened` / `layoutDesignerWillBeClosed` / `openLayoutDesigners()` hooks, tabified `Item Properties` docking, `View > Panels` action, and `_disposed` cleanup. |

---

## 4. Lifecycle, Testing & Compatibility

- **Dual QGIS 3.34+ / 4.x support**:
  - `qgisMinimumVersion=3.34`, `qgisMaximumVersion=4.99`, `supportsQt6=True`.
  - Import Qt exclusively via `qgis.PyQt` and centralize version shims in `qt_compat.py`.
- **Safe teardown**:
  - Guard all queued callbacks (`QTimer`), `QgsProject` signals, and `QgsLayoutDesignerInterface` hooks with `self._disposed` checked at entry and flipped at the top of `cleanup()` / `unload()`.
- **Headless testing (`QT_QPA_PLATFORM=offscreen`)**:
  - Unit tests in `tests/` exercise `theme_model.py` and `layout_links.py` directly against `QgsProject.instance()` + `QgsPrintLayout` + `QgsMapLayerStyleManager`, plus unload/cleanup safety.
- **Ridge synergy**:
  - Zero runtime dependency on Ridge.
  - Because Ridge maintains `Ridge: <Phase>` themes and tracks seeded layers without re-adding layers intentionally turned off (`ridge/phase_theme_seeded/<pid>`), customizing `Ridge: <Phase>` themes or building custom multi-phase overlay themes in Theme Organizer works seamlessly alongside Ridge.
