"""QGIS plugin entry point for Theme-o-Rama."""

from __future__ import annotations


def classFactory(iface):
    """Instantiate the Theme-o-Rama plugin for QGIS."""
    from .plugin import ThemeORamaPlugin

    return ThemeORamaPlugin(iface)
