"""QGIS plugin entry point for Theme Organizer."""

from __future__ import annotations


def classFactory(iface):
    """Instantiate the Theme Organizer plugin for QGIS."""
    from .plugin import ThemeOrganizerPlugin

    return ThemeOrganizerPlugin(iface)
