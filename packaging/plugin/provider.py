from pathlib import Path

from qgis.core import Qgis, QgsApplication, QgsProcessingProvider, QgsProject, QgsVectorLayer

from .layer_names import geometry_layer_name, module_name, polygon_modules

from .split import SplitPlotDxf
from .fill import FillPlotLayerAttributes
from .style import PlotFeatureStyles
from .export import ExportPlotLayers


class PlotProvider(QgsProcessingProvider):
    def id(self):
        return "budiantu"

    def name(self):
        return "CAD 转 GIS 布点图"

    def loadAlgorithms(self):
        for algorithm in (SplitPlotDxf, FillPlotLayerAttributes, PlotFeatureStyles, ExportPlotLayers):
            self.addAlgorithm(algorithm())


class PlotMapPlugin:
    def __init__(self):
        self.provider = None
        self.project = None

    def initProcessing(self):
        if self.provider is None:
            provider = PlotProvider()
            if not QgsApplication.processingRegistry().addProvider(provider):
                raise RuntimeError("无法注册CAD 转 GIS 布点图工具")
            self.provider = provider

    def initGui(self):
        self.initProcessing()
        if self.project is None:
            self.project = QgsProject.instance()
            self.project.layersAdded.connect(self.update_work_layer_names)
            self.project.layersRemoved.connect(self.update_work_layer_names)
            self.update_work_layer_names()

    def update_work_layer_names(self, *_):
        layers = self.project.mapLayers().values()
        areas = polygon_modules(layers)
        for layer in layers:
            if not isinstance(layer, QgsVectorLayer) or layer.providerType() != "ogr":
                continue
            path = Path(layer.source().partition("|")[0])
            # Only migrate default display names on files created by the split tool.
            folder = path.parent
            if folder.name in ("线", "面"):
                folder = folder.parent
            module = module_name(path.stem)
            if (folder.name != "按图层拆分" or not folder.parent.name.startswith("布点图_")
                    or path.suffix.lower() != ".geojson" or layer.name() not in {path.stem, module, module + "Outline"}):
                continue
            name = geometry_layer_name(module, layer.geometryType() == Qgis.GeometryType.Line, areas)
            if name != layer.name():
                layer.setName(name)

    def unload(self):
        if self.project is not None:
            self.project.layersAdded.disconnect(self.update_work_layer_names)
            self.project.layersRemoved.disconnect(self.update_work_layer_names)
            self.project = None
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None
