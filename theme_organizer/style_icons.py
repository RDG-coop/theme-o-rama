"""Render Layers-panel-style symbology preview icons for any layer and named style."""

from __future__ import annotations

from qgis.core import (
    QgsFeatureRenderer,
    QgsIconUtils,
    QgsMultiBandColorRenderer,
    QgsPalettedRasterRenderer,
    QgsRasterContourRenderer,
    QgsRasterLayer,
    QgsRasterSingleColorRenderer,
    QgsReadWriteContext,
    QgsSingleBandGrayRenderer,
    QgsSingleBandPseudoColorRenderer,
    QgsSymbolLayerUtils,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QRectF, QSize, Qt
from qgis.PyQt.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPalette, QPixmap
from qgis.PyQt.QtWidgets import QApplication
from qgis.PyQt.QtXml import QDomDocument

from .qt_compat import qt_enum

_RASTER_RENDERER_CLASSES = {
    "singlebandgray": QgsSingleBandGrayRenderer,
    "singlebandpseudocolor": QgsSingleBandPseudoColorRenderer,
    "paletted": QgsPalettedRasterRenderer,
    "multibandcolor": QgsMultiBandColorRenderer,
    "singlecolor": QgsRasterSingleColorRenderer,
    "contour": QgsRasterContourRenderer,
}


def _parse_style_doc(layer, style_name: str) -> QDomDocument | None:
    mgr = layer.styleManager() if hasattr(layer, "styleManager") else None
    if mgr is None or not style_name or style_name not in mgr.styles():
        return None
    st = mgr.style(style_name)
    if st is None:
        return None
    xml = st.xmlData()
    if not xml:
        return None
    doc = QDomDocument()
    if not doc.setContent(xml):
        return None
    return doc


def _read_xml_opacity(doc: QDomDocument, fallback: float = 1.0) -> float:
    root = doc.documentElement()
    op_el = root.firstChildElement("layerOpacity")
    if not op_el.isNull():
        try:
            return max(0.0, min(1.0, float(op_el.text())))
        except ValueError:
            pass
    rr_nodes = doc.elementsByTagName("rasterrenderer")
    if rr_nodes.count() > 0:
        rr = rr_nodes.at(0).toElement()
        if rr.hasAttribute("opacity"):
            try:
                return max(0.0, min(1.0, float(rr.attribute("opacity"))))
            except ValueError:
                pass
    return fallback


def _apply_opacity(pm: QPixmap, opacity: float) -> QPixmap:
    if opacity >= 0.99 or pm.isNull():
        return pm
    out = QPixmap(pm.size())
    out.fill(qt_enum(Qt, "GlobalColor", "transparent"))
    p = QPainter(out)
    try:
        p.setOpacity(max(0.15, float(opacity)))
        p.drawPixmap(0, 0, pm)
    finally:
        p.end()
    return out


def _vector_renderer_and_opacity(layer: QgsVectorLayer, style_name: str) -> tuple[object | None, float]:
    mgr = layer.styleManager() if hasattr(layer, "styleManager") else None
    cur = mgr.currentStyle() if mgr is not None else ""
    if not style_name or style_name == cur or mgr is None or style_name not in mgr.styles():
        return layer.renderer(), float(layer.opacity())
    doc = _parse_style_doc(layer, style_name)
    if doc is None:
        return layer.renderer(), float(layer.opacity())
    el = doc.documentElement().firstChildElement("renderer-v2")
    renderer = QgsFeatureRenderer.load(el, QgsReadWriteContext()) if not el.isNull() else None
    return renderer or layer.renderer(), _read_xml_opacity(doc, float(layer.opacity()))


def _vector_pixmap(renderer, size: int, opacity: float) -> QPixmap | None:
    if renderer is None or not hasattr(renderer, "legendSymbolItems"):
        return None
    items = [it for it in renderer.legendSymbolItems() if it.symbol() is not None]
    if not items:
        return None
    if len(items) == 1:
        pm = QgsSymbolLayerUtils.symbolPreviewPixmap(items[0].symbol(), QSize(size, size))
        return _apply_opacity(pm, opacity) if not pm.isNull() else None

    # Multi-rule / categorized / graduated: tile up to 4 rule swatches cleanly in a grid
    out = QPixmap(size, size)
    out.fill(qt_enum(Qt, "GlobalColor", "transparent"))
    half = max(4, (size - 2) // 2)
    positions = ((0, 0), (half + 2, 0), (0, half + 2), (half + 2, half + 2))
    p = QPainter(out)
    try:
        p.setOpacity(max(0.15, float(opacity)))
        for sym_item, (x, y) in zip(items[:4], positions):
            sub = QgsSymbolLayerUtils.symbolPreviewPixmap(sym_item.symbol(), QSize(half, half))
            if not sub.isNull():
                p.drawPixmap(x, y, sub)
    finally:
        p.end()
    return out


def _colors_from_raster_renderer(rr) -> list[QColor]:
    if rr is None:
        return []
    colors: list[QColor] = []
    if hasattr(rr, "legendSymbologyItems"):
        for _label, color in rr.legendSymbologyItems():
            if isinstance(color, QColor) and color.isValid():
                colors.append(color)
    if not colors and hasattr(rr, "color"):
        c = rr.color()
        if isinstance(c, QColor) and c.isValid():
            colors.append(c)
    return colors


def _raster_colors_and_opacity(layer: QgsRasterLayer, style_name: str) -> tuple[list[QColor], float]:
    mgr = layer.styleManager() if hasattr(layer, "styleManager") else None
    cur = mgr.currentStyle() if mgr is not None else ""
    if not style_name or style_name == cur or mgr is None or style_name not in mgr.styles():
        rr = layer.renderer()
        return _colors_from_raster_renderer(rr), float(layer.opacity())

    doc = _parse_style_doc(layer, style_name)
    if doc is None:
        return [], float(layer.opacity())
    opacity = _read_xml_opacity(doc, float(layer.opacity()))
    rr_nodes = doc.elementsByTagName("rasterrenderer")
    if rr_nodes.count() > 0:
        rr_el = rr_nodes.at(0).toElement()
        cls = _RASTER_RENDERER_CLASSES.get(rr_el.attribute("type"))
        if cls is not None:
            rr = cls.create(rr_el, layer.dataProvider())
            if rr is not None:
                if hasattr(rr, "opacity"):
                    opacity = max(0.0, min(1.0, float(rr.opacity())))
                return _colors_from_raster_renderer(rr), opacity

    colors = []
    nodes = doc.elementsByTagName("item")
    for i in range(nodes.count()):
        el = nodes.at(i).toElement()
        col_str = el.attribute("color")
        if col_str:
            c = QColor(col_str)
            if c.isValid():
                colors.append(c)
    return colors, opacity


def _raster_pixmap(colors: list[QColor], size: int, opacity: float) -> QPixmap | None:
    if not colors:
        return None
    out = QPixmap(size, size)
    out.fill(qt_enum(Qt, "GlobalColor", "transparent"))
    p = QPainter(out)
    try:
        p.setOpacity(max(0.15, float(opacity)))
        rect = QRectF(1.0, 1.0, size - 2.0, size - 2.0)
        if len(colors) == 1:
            p.fillRect(rect, colors[0])
        else:
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            n = len(colors) - 1
            for i, col in enumerate(colors):
                grad.setColorAt(i / n, col)
            p.fillRect(rect, grad)
        border = QColor(128, 128, 128, 160)
        app = QApplication.instance()
        if app is not None:
            border = QColor(app.palette().color(qt_enum(QPalette, "ColorRole", "Mid")))
            border.setAlpha(180)
        p.setPen(border)
        p.drawRect(rect)
    finally:
        p.end()
    return out


def style_icon_for_layer(layer, style_name: str = "", size: int = 16) -> QIcon:
    """Return an icon showing the symbology of `style_name` on `layer` (falling back to type icon)."""
    if layer is None:
        return QIcon()

    pm: QPixmap | None = None
    opacity = float(layer.opacity()) if hasattr(layer, "opacity") else 1.0

    if isinstance(layer, QgsVectorLayer):
        renderer, opacity = _vector_renderer_and_opacity(layer, style_name)
        pm = _vector_pixmap(renderer, size, opacity)
    elif isinstance(layer, QgsRasterLayer):
        colors, opacity = _raster_colors_and_opacity(layer, style_name)
        pm = _raster_pixmap(colors, size, opacity)
    elif style_name:
        doc = _parse_style_doc(layer, style_name)
        if doc is not None:
            opacity = _read_xml_opacity(doc, opacity)

    if pm is not None and not pm.isNull():
        return QIcon(pm)

    base = QgsIconUtils.iconForLayer(layer)
    if base is not None and not base.isNull():
        if opacity < 0.99:
            return QIcon(_apply_opacity(base.pixmap(QSize(size, size)), opacity))
        return base
    return QIcon()
