"""Qt5 (QGIS 3.34+) and Qt6 (QGIS 4.x) compatibility helpers."""

from __future__ import annotations

from qgis.PyQt import QtGui, QtWidgets

try:
    QAction = QtGui.QAction  # PyQt6
except AttributeError:  # pragma: no cover - PyQt5 fallback
    QAction = QtWidgets.QAction

try:
    from qgis.PyQt import sip as _sip  # type: ignore[attr-defined]
except ImportError:  # pragma: no cover - older sip fallback
    _sip = None


def qt_enum(owner, group_name: str, member_name: str):
    """Return a scoped Qt6/PyQt6 enum value or fall back to PyQt5 unscoped attribute."""
    group = getattr(owner, group_name, None)
    if group is not None and hasattr(group, member_name):
        return getattr(group, member_name)
    return getattr(owner, member_name)


def exec_compat(widget, *args):
    """Call `.exec()` on PyQt6 or `.exec_()` on PyQt5."""
    if hasattr(widget, "exec"):
        return widget.exec(*args)
    return widget.exec_(*args)


def is_deleted(obj) -> bool:
    """Return True if a wrapped Qt C++ object has already been deleted."""
    if obj is None:
        return True
    if _sip is not None:
        try:
            return bool(_sip.isdeleted(obj))
        except (TypeError, RuntimeError):
            return True
    return False
