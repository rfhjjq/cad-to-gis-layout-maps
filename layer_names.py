"""Business module names shared by the processing tools."""

from qgis.core import Qgis, QgsVectorLayer


_STANDARD_NAMES = {
    spelling.casefold(): name
    for name in ("Annotation", "Building", "Guide", "Pit", "Rail", "RingNumber", "River", "Road", "Station")
    for spelling in (name, name + "s")
}


def module_name(name):
    """Resolve old CAD names without guessing singulars for custom identifiers."""
    if len(name) > len("Outline") and name.casefold().endswith("outline"):
        base = name[:-len("Outline")].rstrip("_.-")
        if base and base.casefold() in _STANDARD_NAMES:
            return _STANDARD_NAMES[base.casefold()]
    return _STANDARD_NAMES.get(name.casefold(), name)


def map_layer_stem(name):
    name = name.strip()
    stem, _, suffix = name.rpartition(".")
    return stem if suffix.casefold() in ("json", "geojson") else name


def polygon_modules(layers):
    return {module_name(map_layer_stem(layer.name())) for layer in layers
            if isinstance(layer, QgsVectorLayer) and layer.geometryType() == Qgis.GeometryType.Polygon}


def geometry_layer_name(module, is_line, areas):
    return module + "Outline" if is_line and module in areas else module
