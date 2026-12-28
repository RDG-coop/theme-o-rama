# Theme Organizer

A QGIS plugin (`QGIS 3.34+` / PyQt5 and `QGIS 4.x` / PyQt6) for editing QGIS Map Themes and per-layer named styles offline, auditing which Print Layout map frames use each theme, and managing themes directly inside Print Layout Designers.

## Features

- **Offline Map Theme editing:** Toggle layer visibility (including tri-state layer groups), switch per-layer named styles, and sync `checkedGroupNodes` without altering the active main map canvas until you click **Apply**.
- **Symbology-aware layer tree:** Shows live layer & style preview swatches (single symbol, categorized/graduated/rule-based tiles, and raster gradients).
- **Discoverable named style workflow:**
  - Choose a layer's named style or select **Add Style…** directly from its **Named Style** dropdown (creates and assigns a style offline without touching the canvas).
  - Double-click any layer name or symbol (or right-click → **Layer Properties…**) to open Symbology Properties with that layer's active theme style pre-selected, restoring the canvas style afterward.
- **Bulk editing:** Shift/Command multi-select layers (and focus-safe row dropdowns) with Show, Hide, Toggle, Isolate, Invert, bulk named-style assignment, and Copy Selection to Other Themes.
- **Print Layout integration:** Lists every Print Layout map frame linked to a theme (double-click to jump to it) and adds a synchronized **Theme Organizer** dock inside Print Layout Designers.

## Installation

### From the RDG QGIS Plugin Repository
1. In QGIS, open **Plugins → Manage and Install Plugins… → Settings**.
2. Add the RDG plugin repository URL (enable **Show also experimental plugins** while `experimental=True`).
3. Search for **Theme Organizer** and click **Install Plugin**.

### From a Release ZIP
1. Download `theme_organizer-<version>.zip` from [Releases](https://github.com/RDG-coop/theme-organizer/releases).
2. In QGIS, open **Plugins → Manage and Install Plugins… → Install from ZIP**.

## Development

```bash
# Run headless tests against QGIS 4.x
make test PYTHON=/Applications/QGIS-final-4_4_0.app/Contents/MacOS/python

# Run headless tests against QGIS 3.44 (macOS bundle wrapper workaround for space in path)
PYTHONHOME="/Applications/QGIS 3-44.app/Contents/Frameworks" \
  make test PYTHON="/Applications/QGIS 3-44.app/Contents/MacOS/python3.12"

# Lint and package distributable ZIP into dist/
make lint
make package
```

## License

GNU General Public License v3.0 or later — see [LICENSE](LICENSE).
