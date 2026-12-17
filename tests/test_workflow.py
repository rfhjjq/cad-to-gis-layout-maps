"""Run with QGIS Python and the Processing plugin on PYTHONPATH."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from qgis.core import (
    QgsApplication, QgsCoordinateReferenceSystem, QgsExpressionContext, QgsExpressionContextScope, QgsProcessingContext,
    QgsProcessingException, QgsProcessingFeatureSourceDefinition, QgsProcessingFeedback,
    QgsProject, QgsSymbolLayer, QgsVectorLayer,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QDesktopServices
from qgis.gui import QgsMessageBar
from qgis.PyQt.QtWidgets import QMainWindow

ROOT = Path(__file__).resolve().parents[1]


def script(stem, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"布点图-{stem}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, getattr(module, name)().create()


class Workflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = tempfile.TemporaryDirectory()
        cls.app = QgsApplication([], True, cls.profile.name)
        cls.app.initQgis()
        _, cls.split = script("DXF拆分与字段重组", "SplitPlotDxf")
        cls.fill_module, cls.fill = script("图层字段内容填充", "FillPlotLayerAttributes")
        cls.style_module, cls.style = script("逐要素样式配置", "PlotFeatureStyles")
        cls.export_module, cls.export = script("平台图层导出", "ExportPlotLayers")

    @classmethod
    def tearDownClass(cls):
        QgsApplication.exitQgis()
        cls.profile.cleanup()

    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.folder = Path(self.work.name)
        self.project = QgsProject.instance()
        self.addCleanup(self.project.clear)
        self.context = QgsProcessingContext()
        self.context.setProject(self.project)
        self.feedback = QgsProcessingFeedback()

    def run_tool(self, tool, **params):
        return tool.processAlgorithm(params, self.context, self.feedback)

    def layer(self, name, geom, items):
        path = self.folder / f"{name}.geojson"
        features = [{"type": "Feature", "properties": props,
                     "geometry": {"type": geom, "coordinates": xy}} for xy, props in items]
        path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
        layer = QgsVectorLayer(str(path), name, "ogr")
        self.assertTrue(layer.isValid())
        layer.setCrs(QgsCoordinateReferenceSystem())
        self.project.addMapLayer(layer)
        return layer

    def apply_style(self, layer, changes):
        _, revision = self.style_module.layer_rows(layer)
        payload = {"layer": layer.id(), "revision": revision, "changes": changes}
        return self.run_tool(self.style, INPUT=layer, STYLES=json.dumps(payload))

    def test_parallel_sections_and_ordered_paste(self):
        xy = [(0, 0), (0, .4), (1, 0), (1.5, .4), (2, 0), (3, .4)]
        src = self.layer("source", "Point", [(p, {"Layer": "RingNumber"}) for p in xy])
        output = self.run_tool(self.split, SOURCE=src.source(), DIRECTORY=str(self.folder))
        path = output["GEOJSONS"][0]
        layer = QgsVectorLayer(path, "RingNumber", "ogr")
        self.project.addMapLayer(layer)
        data = json.loads(Path(path).read_text())
        self.assertEqual([f["geometry"]["coordinates"] for f in data["features"]],
                         [[0, 0], [1, 0], [2, 0], [0, .4], [1.5, .4], [3, .4]])
        ranges = self.fill.section_ranges(layer)
        self.assertEqual([(r["first"], r["last"], r["needs_review"]) for r in ranges],
                         [(1, 3, True), (4, 6, True)])
        params = dict(INPUT=layer, SECTION=2, ORDERED=True, PASTE="Location\n下行\n下行\n下行", EDIT_INPUT=True)
        with self.assertRaisesRegex(QgsProcessingException, "待核"):
            self.run_tool(self.fill, **params)
        self.assertFalse(layer.isEditable())
        self.run_tool(self.fill, REVIEWED=True, **params)
        self.assertTrue(layer.commitChanges())
        self.assertEqual(self.fill.section_ranges(layer), ranges)

        parent = QMainWindow()
        canvas = Mock()
        with patch.object(self.fill_module, "iface", SimpleNamespace(mapCanvas=lambda: canvas)):
            dialog = self.fill.create().createCustomParametersWidget(parent)
            panel = dialog.mainWidget()
            panel.setParameters({"INPUT": layer.id(), "ORDERED": True, "SECTION": 2, "PASTE": params["PASTE"]})
            self.assertIn("下行", panel.sections.currentText())
            endpoints = [f.id() for f in layer.getFeatures() if f["FID"] in (4, 6)]
            flashes = canvas.flashFeatureIds.call_args_list[-2:]
            self.assertEqual({call.args[1][0] for call in flashes}, set(endpoints))
            self.assertEqual(len({call.args[2].name() for call in flashes}), 2)
            self.assertFalse(panel.reviewed.isChecked())
            panel.reviewed.setChecked(True)
            self.assertTrue(panel.createProcessingParameters()["REVIEWED"])
            panel.sections.setCurrentIndex(1)
            self.assertFalse(panel.reviewed.isChecked())

    def test_legacy_sequential_numbers(self):
        layer = self.layer("old", "Point", [([i, 0], {"FID": i, "Location": label})
                                           for i, label in enumerate(["A", "B", "A"], 1)])
        with self.assertRaisesRegex(QgsProcessingException, "缺少"):
            self.run_tool(self.fill, INPUT=layer, ORDERED=True, REVIEWED=True,
                          EDIT_INPUT=True, PASTE="Location\n上行\n上行\n上行")
        self.run_tool(self.fill, INPUT=layer, EDIT_INPUT=True, PASTE="FID\tLocation\n2\t下行")
        self.assertEqual([f["Location"] for f in layer.getFeatures()], ["A", "下行", "A"])

    def test_collapsed_field_settings_stay_hidden_on_layer_change(self):
        first = self.layer("RingNumber", "Point", [([0, 0], {"FID": 1, "Location": "上行"})])
        other = self.layer("StationOutline", "LineString", [([[0, 0], [1, 0]], {"FID": 1, "Color": "", "Remark": ""})])
        parent = QMainWindow()
        dialog = self.fill.create().createCustomParametersWidget(parent)
        panel = dialog.mainWidget()
        panel.setParameters({"INPUT": first.id()})
        dialog.window().show()
        self.app.processEvents()
        key = panel.parameter_wrappers["KEY"]
        panel.setParameters({"INPUT": other.id()})
        self.app.processEvents()
        self.assertTrue(panel.advanced.isCollapsed())
        self.assertFalse(key.wrappedLabel().isVisible())
        self.assertFalse(key.wrappedWidget().isVisible())
        self.assertFalse(panel.target_fields.isVisible())
        self.assertIn("Color", panel.editor.placeholderText())
        panel.advanced.setCollapsed(False)
        self.assertTrue(key.wrappedWidget().isVisible())
        panel.target_fields.setCheckedItems(["Color"])
        self.assertEqual(panel.editor.placeholderText().splitlines()[-1], "FID\tColor")
        panel.advanced.setCollapsed(True)
        panel.parameter_wrappers["ORDERED"].wrappedWidget().click()
        panel.advanced.setCollapsed(False)
        self.assertFalse(key.wrappedWidget().isVisible())
        self.assertTrue(panel.target_fields.isVisible())
        self.assertEqual(panel.editor.placeholderText().splitlines()[-1], "Color")
        dialog.window().hide()

    def test_collapsed_split_options_keep_start_fid_hidden(self):
        parent = QMainWindow()
        dialog = self.split.create().createCustomParametersWidget(parent)
        panel = dialog.mainWidget()
        dialog.window().show()
        self.app.processEvents()
        panel.use_loaded_layers.click()
        start = panel.parameter_wrappers["START_FID"]
        self.assertTrue(panel.advanced.isCollapsed())
        self.assertFalse(start.wrappedLabel().isVisible())
        self.assertFalse(start.wrappedWidget().isVisible())
        panel.advanced.setCollapsed(False)
        self.assertTrue(start.wrappedWidget().isVisible())
        panel.parameter_wrappers["KEEP_POINT_KEY"].wrappedWidget().click()
        panel.advanced.setCollapsed(True)
        panel.advanced.setCollapsed(False)
        self.assertFalse(start.wrappedWidget().isVisible())
        dialog.window().hide()

    def test_selected_fields_control_hint_workbook_and_paste(self):
        from osgeo import gdal

        layer = self.layer("Sensors", "Point", [
            ([0, 0], {"FID": 1, "PointCode": "2", "Zone": "A", "Remark": ""}),
            ([1, 0], {"FID": 2, "PointCode": "1", "Zone": "B", "Remark": ""}),
        ])
        parent = QMainWindow()
        dialog = self.fill.create().createCustomParametersWidget(parent)
        panel = dialog.mainWidget()
        panel.setParameters({"INPUT": layer.id(), "KEY": "PointCode", "TARGET_FIELDS": ["Zone"]})
        self.assertEqual(panel.editor.placeholderText().splitlines()[-1], "PointCode\tZone")
        path = self.folder / "所选字段.xlsx"
        with patch.object(self.fill_module, "QFileDialog") as picker:
            picker.return_value.selectedFiles.return_value = [str(path)]
            picker.return_value.exec.return_value = True
            panel.export_button.click()
        book = gdal.OpenEx(str(path), gdal.OF_VECTOR, open_options=["HEADERS=FORCE"])
        self.assertEqual([list(f.items().items()) for f in book.GetLayer(0)],
                         [[("PointCode", "1"), ("Zone", "B")], [("PointCode", "2"), ("Zone", "A")]])
        for pasted in ["FID\tZone\n1\tC", "PointCode\tRemark\n1\tC"]:
            panel.editor.setPlainText(pasted)
            panel.update_status()
            self.assertIn("不一致", panel.status.text())
            with self.assertRaisesRegex(QgsProcessingException, "不一致"):
                self.run_tool(self.fill, **panel.createProcessingParameters())
            self.assertFalse(layer.isEditable())
        panel.editor.setPlainText("PointCode\tZone\n1\tC")
        panel.update_status()
        self.assertEqual(panel.status.text(), "1 行数据，填写 Zone")
        self.run_tool(self.fill, **panel.createProcessingParameters())
        self.assertEqual([f["Zone"] for f in layer.getFeatures()], ["A", "C"])
        panel.parameter_wrappers["ORDERED"].setParameterValue(True, self.context)
        self.assertEqual(panel.editor.placeholderText().splitlines()[-1], "Zone")
        panel.parameter_wrappers["ORDERED"].setParameterValue(False, self.context)
        other = self.layer("Rails", "LineString", [([[0, 0], [0, 1]], {"FID": 1, "LineWidth": 2})])
        panel.setParameters({"INPUT": other.id()})
        self.assertEqual(panel.target_fields.checkedItems(), [])
        self.assertIn("LineWidth", panel.editor.placeholderText())
        self.assertNotIn("Zone", panel.editor.placeholderText())
        self.assertNotIn("RingNumber", panel.editor.placeholderText())
        panel.target_fields.setCheckedItems(["LineWidth"])
        self.assertTrue(other.startEditing())
        self.assertTrue(other.deleteAttribute(other.fields().indexFromName("LineWidth")))
        self.app.processEvents()
        self.assertEqual(panel.target_fields.checkedItems(), [])
        self.assertNotIn("LineWidth", panel.editor.placeholderText())

    def test_excel_export_before_paste(self):
        from osgeo import ogr

        layer = self.layer("RingNumber", "Point", [
            ([i, 0], {"Remark": "原备注", "FID": i, "RingNumber": ring})
            for i, ring in [(8, "0020"), (3, "0018")]
        ])
        parent = QMainWindow()
        dialog = self.fill.create().createCustomParametersWidget(parent)
        panel = dialog.mainWidget()
        panel.setParameters({"INPUT": layer.id()})
        self.assertTrue(panel.export_button.isEnabled())
        self.assertEqual(panel.editor.toPlainText(), "")
        path = self.folder / "属性底稿.xlsx"
        with patch.object(self.fill_module, "QFileDialog") as picker:
            chooser = picker.return_value
            chooser.selectedFiles.return_value = [str(path)]
            chooser.exec.return_value = False
            panel.export_button.click()
            self.assertFalse(path.exists())
            self.assertIsNone(panel.message_bar.currentItem())
            chooser.exec.return_value = True
            chooser.selectedFiles.return_value = [str(path.with_suffix(".txt"))]
            panel.export_button.click()
            self.assertIn("导出失败", panel.message_bar.currentItem().text())
            self.assertIsNone(panel.message_bar.currentItem().widget())
            panel.message_bar.clearWidgets()
            chooser.selectedFiles.return_value = [str(path)]
            panel.export_button.click()
            notice = panel.message_bar.currentItem()
            self.assertIn("已导出 2 行到 属性底稿.xlsx", notice.text())
            self.assertEqual(notice.widget().text(), "打开成果目录")
            with patch.object(QDesktopServices, "openUrl") as open_url:
                notice.widget().click()
                open_url.assert_called_once()
                self.assertEqual(Path(open_url.call_args.args[0].toLocalFile()), path.parent.resolve())
            book = ogr.Open(str(path))
            sheet = book.GetLayer(0)
            self.assertEqual(sheet.GetLayerDefn().GetGeomFieldCount(), 0)
            self.assertEqual([list(row.items().items()) for row in sheet], [
                [("FID", 3), ("Remark", "原备注"), ("RingNumber", "0018")],
                [("FID", 8), ("Remark", "原备注"), ("RingNumber", "0020")],
            ])
            book = sheet = None
            self.assertFalse(layer.isEditable())
            panel.editor.setPlainText("FID\tRemark\n3\t已补充")
            self.run_tool(self.fill, **panel.createProcessingParameters())
            feature = next(f for f in layer.getFeatures() if f["FID"] == 3)
            self.assertEqual(feature["Remark"], "已补充")
            layer.selectByIds([feature.id()])
            panel.setParameters({"INPUT": QgsProcessingFeatureSourceDefinition(layer.id(), True)})
            panel.export_button.click()
            book = ogr.Open(str(path))
            self.assertEqual([f.items() for f in book.GetLayer(0)], [
                {"FID": 3, "Remark": "已补充", "RingNumber": "0018"}])

    def test_ordered_workbook_uses_selected_section_and_field_order(self):
        from osgeo import gdal

        layer = self.layer("RingNumber", "Point", [
            ([i, 0], {"FID": str(i), "Location": "下行", "RingNumber": f"{i:04d}"})
            for i in (11, 8, 10, 9)
        ])
        layer.setCustomProperty(self.fill.SECTION_RANGES, [
            {"section": 1, "first": 8, "last": 8}, {"section": 2, "first": 9, "last": 11}])
        parent = QMainWindow()
        dialog = self.fill.create().createCustomParametersWidget(parent)
        panel = dialog.mainWidget()
        panel.setParameters({"INPUT": layer.id(), "ORDERED": True, "SECTION": 2, "TARGET_FIELDS": ["RingNumber"]})
        self.assertEqual(panel.editor.placeholderText().splitlines()[-1], "RingNumber")
        path = self.folder / "区段.xlsx"
        with patch.object(self.fill_module, "QFileDialog") as picker:
            picker.return_value.selectedFiles.return_value = [str(path)]
            picker.return_value.exec.return_value = True
            panel.export_button.click()
        book = gdal.OpenEx(str(path), gdal.OF_VECTOR, open_options=["HEADERS=FORCE", "FIELD_TYPES=STRING"])
        self.assertEqual([f.items() for f in book.GetLayer(0)], [{"RingNumber": n} for n in ("0009", "0010", "0011")])

    def test_style_and_export(self):
        for polygon in (False, True):
            name = "Pit" if polygon else "Road"
            geom = "Polygon" if polygon else "LineString"
            coords = [[[0, 0], [1, 1], [0, 1], [0, 0]]] if polygon else [[0, 0], [1, 1]]
            layer = self.layer(name, geom, [(coords, {"FID": i, "Color": "#336699", "LineWidth": width,
                                                      "BorderColor": "#44556680", "LineType": kind})
                                           for i, (kind, width) in enumerate([("DASH", 2.), (" ", 1.), (None, 0.)], 1)])
            features = list(layer.getFeatures())
            self.apply_style(layer, {features[0].id(): ["#336699", 2., 45.]})
            symbol = layer.renderer().symbol()
            for f, expected in zip(features, [(False, True), (True, False), (False, False)]):
                ctx = QgsExpressionContext()
                ctx.appendScope(QgsExpressionContextScope())
                ctx.setFields(layer.fields())
                ctx.setFeature(f)
                enabled = []
                for i in range(int(polygon), symbol.symbolLayerCount()):
                    part = symbol.symbolLayer(i)
                    self.assertEqual(part.useCustomDashPattern(), i == int(polygon) + 1)
                    prop = part.dataDefinedProperties().property(QgsSymbolLayer.Property.LayerEnabled)
                    self.assertTrue(prop.asExpression())
                    enabled.append(prop.valueAsBool(ctx)[0])
                self.assertEqual(tuple(enabled), expected)
            colors = [f["BorderColor"] for f in layer.getFeatures()]
            paste = "FID\tColor\n1\t#FF0000"
            copy = self.run_tool(self.fill, INPUT=layer, OUTPUT="memory:", PASTE=paste)
            expected = [colors[0] if polygon else "#FF000080", *colors[1:]]
            self.assertEqual([f["BorderColor"] for f in self.context.getMapLayer(copy["OUTPUT"]).getFeatures()], expected)
            self.assertEqual([f["BorderColor"] for f in layer.getFeatures()], colors)
            self.run_tool(self.fill, INPUT=layer, EDIT_INPUT=True, PASTE=paste)
            self.assertEqual([f["BorderColor"] for f in layer.getFeatures()], expected)
            result = self.run_tool(self.export, LAYERS=[layer], DIRECTORY=str(self.folder))
            exported = json.loads((Path(result["RESULT"]) / f"{name}.json").read_text())["features"]
            self.assertEqual(exported[0]["properties"]["BorderColor"], expected[0])
            self.assertEqual(["LineType" in f["properties"] for f in exported], [True, False, False])
            self.run_tool(self.fill, INPUT=layer, EDIT_INPUT=True, PASTE="FID\tColor\tBorderColor\n1\t#FF0000\t#12345677")
            self.assertEqual(layer.getFeature(features[0].id())["BorderColor"], "#12345677")

    def test_correct_bad_width_in_dialog(self):
        layer = self.layer("Roads", "LineString", [([[0, 0], [i, 1]], {"FID": i, "LineWidth": width})
                                                   for i, width in enumerate([-2., 1.], 1)])
        for value in ["-1", "nan", "inf"]:
            with self.assertRaisesRegex(QgsProcessingException, "线宽"):
                self.run_tool(self.fill, INPUT=layer, EDIT_INPUT=True, PASTE=f"FID\tLineWidth\n1\t{value}")
        parent = QMainWindow()
        dialog = self.style.create().createCustomParametersWidget(parent)
        panel = dialog.mainWidget()
        panel.setParameters({"INPUT": layer.id()})
        self.assertEqual(panel.table.rowCount(), 2)
        cell = panel.table.item(0, 3)
        self.assertTrue(cell.toolTip())
        with self.assertRaisesRegex(QgsProcessingException, "编号 1"):
            self.run_tool(self.style, **panel.createProcessingParameters())
        self.assertFalse(layer.isEditable())
        cell.setData(Qt.ItemDataRole.EditRole, 2.5)
        self.assertFalse(cell.toolTip())
        self.run_tool(self.style, **panel.createProcessingParameters())
        self.assertEqual([f["LineWidth"] for f in layer.getFeatures()], [2.5, 1.])

    def test_style_columns_follow_selected_layer_fields(self):
        parent = QMainWindow()
        dialog = self.style.create().createCustomParametersWidget(parent)
        panel = dialog.mainWidget()
        ring = [[[0, 0], [2, 0], [0, 2], [0, 0]]]
        for name, fields in [("plain", {}), ("width", {"LineWidth": 2.0}),
                             ("opacity", {"Opacity": 0.5}), ("both", {"BorderWidth": 1.0, "Opacity": 0.5})]:
            source = {"FID": 1, "Remark": "", "Color": "#AA1100", **fields}
            layer = self.layer(name, "Polygon", [(ring, source)])
            panel.setParameters({"INPUT": layer.id()})
            width = next((k for k in ("LineWidth", "BorderWidth") if k in fields), None)
            self.assertEqual(panel.table.isColumnHidden(3), width is None)
            self.assertEqual(panel.table.isColumnHidden(4), "Opacity" not in fields)
            self.assertEqual(panel.table.rowCount(), 1, (name, panel.note.text(), panel.parameter_wrappers["INPUT"].parameterValue()))
            panel.table.item(0, 2).setText("#0099FF")
            if width:
                panel.table.item(0, 3).setData(Qt.ItemDataRole.EditRole, 2.5)
            if "Opacity" in fields:
                panel.table.item(0, 4).setData(Qt.ItemDataRole.EditRole, 65.)
            self.run_tool(self.style, **panel.createProcessingParameters())
            self.assertEqual(set(layer.fields().names()), set(source))
            feature = next(layer.getFeatures())
            self.assertEqual(feature["Color"], "#0099FF")
            if width:
                self.assertEqual(feature[width], 2.5)
            if "Opacity" in fields:
                self.assertEqual(feature["Opacity"], 0.65)
            fill = layer.renderer().symbol().symbolLayer(0)
            expression = fill.dataDefinedProperties().property(QgsSymbolLayer.Property.FillColor)
            ctx = QgsExpressionContext()
            ctx.appendScope(QgsExpressionContextScope())
            ctx.setFields(layer.fields())
            ctx.setFeature(feature)
            self.assertTrue(expression.value(ctx)[1])
        layer = self.layer("Roads", "LineString", [([[0, 0], [1, 1]], {
            "FID": 1, "Color": "#224488", "BorderColor": "#22448880", "LineWidth": 2.0})])
        panel.setParameters({"INPUT": layer.id()})
        self.assertFalse(panel.table.isColumnHidden(3))
        self.assertTrue(panel.table.isColumnHidden(4))
        panel.table.item(0, 2).setText("#123456")
        self.run_tool(self.style, **panel.createProcessingParameters())
        self.assertEqual(next(layer.getFeatures())["BorderColor"], "#12345680")
        self.assertTrue(layer.deleteAttribute(layer.fields().indexFromName("LineWidth")))
        self.app.processEvents()
        self.assertTrue(panel.table.isColumnHidden(3))
        self.run_tool(self.style, **panel.createProcessingParameters())
        self.assertNotIn("LineWidth", layer.fields().names())
        self.assertNotIn("Opacity", layer.fields().names())

    def test_export_crs_and_missing_ring_fields(self):
        ring = self.layer("RingNumber", "Point", [([i, 1], {"RingNumber": n, "Location": loc})
                                                 for i, (n, loc) in enumerate([(None, ""), ("001", " "), ("002", "上行")])])
        other = self.layer("RingNumber2", "Point", [([1, 2], {"RingNumber": "", "Location": None})])
        folder = self.folder / "output"
        params = dict(LAYERS=[ring, other], DIRECTORY=str(folder))
        for invalid in ("EPSG:4326", "EPSG:3857", "EPSG:3395"):
            ring.setCrs(QgsCoordinateReferenceSystem(invalid))
            with self.assertRaisesRegex(QgsProcessingException, f"RingNumber.*{invalid}.*平面投影坐标系"):
                self.run_tool(self.export, **params)
        self.assertFalse(folder.exists())

        ring.setCrs(QgsCoordinateReferenceSystem("EPSG:32650"))
        other.setCrs(QgsCoordinateReferenceSystem("EPSG:32649"))
        with self.assertRaisesRegex(QgsProcessingException, "RingNumber.*32650.*RingNumber2.*32649"):
            self.run_tool(self.export, **params)
        other.setCrs(ring.crs())
        self.project.setCrs(QgsCoordinateReferenceSystem("EPSG:32649"))
        with self.assertRaisesRegex(QgsProcessingException, "QGIS 工程的平面坐标系不同"):
            self.run_tool(self.export, **params)
        self.assertFalse(folder.exists())

        self.project.setCrs(ring.crs())
        for other_crs, warning in [(ring.crs(), 0), (QgsCoordinateReferenceSystem(), 1)]:
            other.setCrs(other_crs)
            result = self.run_tool(self.export, **params)
            self.assertEqual(result["UNMATCHED"], 3)
            self.assertEqual(result["CRS_UNVERIFIED"], warning)
            files = sorted(Path(result["RESULT"]).glob("*.json"))
            self.assertEqual(len(files), 2)
            self.assertEqual(json.loads(files[0].read_text())["crs"]["properties"]["name"], "EPSG:32650")
            self.assertEqual("crs" in json.loads(files[1].read_text()), not warning)
            bar = QgsMessageBar()
            with patch.object(self.export_module, "iface", SimpleNamespace(messageBar=lambda: bar)):
                self.export_module.ExportDialog.report_result(SimpleNamespace(feedback=self.feedback), True, result)
            notice = bar.currentItem()
            message = notice.text()
            self.assertIn("3 个点缺少环号或位置", message)
            self.assertEqual("请核对项目坐标系" in message, bool(warning))
            with patch.object(QDesktopServices, "openUrl") as open_url:
                notice.widget().click()
                self.assertEqual(Path(open_url.call_args.args[0].toLocalFile()), Path(result["RESULT"]).resolve())

    def test_export_validates_names_and_conflicting_ring_locations(self):
        ring = self.layer("RingNumber", "Point", [([0, 1, 2], {"RingNumber": "001", "Location": "上行"})])
        other = self.layer("other", "Point", [([0, 1, 3], {"RingNumber": " 001 ", "Location": " 上行 "})])
        folder = self.folder / "output"
        params = dict(LAYERS=[ring, other], DIRECTORY=str(folder))
        for label, message in [("环号点", "英文字母"),
                               ("ringnumber.JSON", "多个图层"),
                               ("RingNumber_20230607", "001.*上行.*指向不同坐标")]:
            other.setName(label)
            with self.assertRaisesRegex(QgsProcessingException, message):
                self.run_tool(self.export, **params)
            self.assertEqual(list(folder.iterdir()), [])

        valid = self.layer("RingNumber_Valid", "Point", [
            ([0, 1, 2], {"RingNumber": "001", "Location": "上行"}),
            ([3, 1, 3], {"RingNumber": "001", "Location": "下行"}),
            ([9, 1, 2], {"RingNumber": "0", "Location": "上行"}),
        ])
        result = self.run_tool(self.export, LAYERS=[ring, valid], DIRECTORY=str(folder))
        self.assertEqual(result["UNMATCHED"], 0)
        file = Path(result["RESULT"]) / "RingNumber.json"
        self.assertEqual(json.loads(file.read_text())["features"][0]["geometry"]["coordinates"], [0, 1, 2])

        zero = self.layer("RingNumberZero", "Point", [([1, 2], {"RingNumber": 0, "Location": "上行"})])
        result = self.run_tool(self.export, LAYERS=[zero], DIRECTORY=str(folder))
        self.assertEqual(result["UNMATCHED"], 0)

    def test_singular_modules_round_trip_lines_and_polygons(self):
        line = [[0, 0], [1, 0]]
        area = [[[0, 0], [1, 0], [1, 1], [0, 0]]]
        old_names = {"Station": ("StationOutline", "Station"), "Building": ("BuildingOutline", "Buildings"),
                     "Road": ("Roads", "Road"), "Rail": ("Rails", "Rail"), "Pit": ("PitOutline", "Pit"),
                     "River": ("RiverOutline", "River"), "Guide": ("Guide", "Guides")}
        records = []
        for line_name, area_name in old_names.values():
            for name, kind, xy, fid in ((line_name, "LineString", line, 15), (area_name, "Polygon", area, 23)):
                records.append({"type": "Feature", "properties": {"Layer": name, "FID": fid, "Remark": name},
                                "geometry": {"type": kind, "coordinates": xy}})
        src = self.folder / "mixed.geojson"
        original = json.dumps({"type": "FeatureCollection", "features": records})
        src.write_text(original)
        result = self.run_tool(self.split, SOURCE=str(src), DIRECTORY=str(self.folder), STYLE_FIELDS=True, LINE_WIDTH=True)
        self.assertEqual(src.read_text(), original)
        self.assertEqual(len(result["GEOJSONS"]), 2 * len(old_names))
        loaded = list(self.context.temporaryLayerStore().mapLayers().values())
        expected_files = set(old_names) | {name + "Outline" for name in old_names}
        self.assertCountEqual([layer.name() for layer in loaded], expected_files)
        for layer in loaded:
            self.assertTrue(layer.isValid())
            self.assertTrue(layer.renderer().symbol())
            self.assertEqual(layer.featureCount(), 1)
            is_line = layer.name().endswith("Outline")
            self.assertEqual("LineWidth" in layer.fields().names(), is_line)
            self.assertEqual("Opacity" in layer.fields().names(), not is_line)
        exported = self.run_tool(self.export, LAYERS=loaded, DIRECTORY=str(self.folder))
        directory = Path(exported["RESULT"])
        self.assertEqual({p.stem for p in directory.glob("*.json")}, expected_files)
        total = json.loads((Path(result["RESULT"]) / "总图.geojson").read_text())
        self.assertEqual({f["properties"]["Layer"] for f in total["features"]}, expected_files)
        for name, (line_name, area_name) in old_names.items():
            for output, kind, xy, remark, fid in ((name + "Outline", "LineString", line, line_name, 15),
                                                  (name, "Polygon", area, area_name, 23)):
                data = json.loads((directory / f"{output}.json").read_text())
                self.assertEqual(data["name"], output)
                feature, = data["features"]
                self.assertEqual(feature["geometry"], {"type": kind, "coordinates": xy})
                self.assertEqual(feature["properties"]["Remark"], remark)
                self.assertEqual(feature["properties"]["FID"], fid)

    def test_new_numbers_are_unique_across_a_modules_work_layers(self):
        line = [[0, 0], [1, 0]]
        area = [[[0, 0], [1, 0], [1, 1], [0, 0]]]
        records = []
        for shape, coords, fid in (("LineString", line, None), ("Polygon", area, 8), ("Polygon", area, None)):
            records.append({"type": "Feature", "properties": {"Layer": "Station", "FID": fid},
                            "geometry": {"type": shape, "coordinates": coords}})
        source = self.folder / "station.geojson"
        source.write_text(json.dumps({"type": "FeatureCollection", "features": records}))
        result = self.run_tool(self.split, SOURCE=str(source), DIRECTORY=str(self.folder))
        numbers = [f["properties"]["FID"] for p in result["GEOJSONS"] for f in json.loads(Path(p).read_text())["features"]]
        self.assertEqual(numbers, [9, 8, 10])

    def test_existing_outline_project_exports_without_renaming_source(self):
        line = self.layer("BuildingOutline", "LineString", [([[0, 0], [1, 0]], {"FID": 1})])
        first = self.run_tool(self.export, LAYERS=[line], DIRECTORY=str(self.folder))
        self.assertEqual([p.name for p in Path(first["RESULT"]).iterdir()], ["Building.json"])
        area = self.layer("Buildings", "Polygon", [([[[0, 0], [1, 0], [1, 1], [0, 0]]], {"FID": 1})])
        for selection, names in (([line], {"BuildingOutline"}), ([area], {"Building"}),
                                 ([area, line], {"Building", "BuildingOutline"})):
            result = self.run_tool(self.export, LAYERS=selection, DIRECTORY=str(self.folder))
            files = list(Path(result["RESULT"]).glob("*.json"))
            self.assertEqual({p.stem for p in files}, names)
            for p in files:
                self.assertEqual(len(json.loads(p.read_text())["features"]), 1)
        self.assertEqual([line.name(), area.name()], ["BuildingOutline", "Buildings"])
        duplicate = self.layer("Building", "LineString", [([[2, 0], [3, 0]], {"FID": 2})])
        with self.assertRaisesRegex(QgsProcessingException, "重复图层"):
            self.run_tool(self.export, LAYERS=[line, area, duplicate], DIRECTORY=str(self.folder))

    def test_legacy_point_fields_and_cad_metadata_cleanup(self):
        first = {"Layer": "Grout", "EntityHandle": "4E67", "PaperSpace": 0, "SubClasses": "AcDbPoint",
                 "Linetype": "ByLayer", "Text": "原标注", "SampleCode": "G01", "ringnumber": "0007"}
        second = {"Layer": "RingNumber_20230607", "EntityHandle": "4E68", "Location": "上行"}
        dxf = self.folder / "source.dxf"
        dxf.touch()

        def write_cad_geojson(source, target, feedback):
            features = [{"type": "Feature", "properties": props,
                         "geometry": {"type": "Point", "coordinates": [i, 1]}}
                        for i, props in enumerate((first, second))]
            target.write_text(json.dumps({"type": "FeatureCollection", "features": features}))

        with patch.object(self.split, "convert_dxf", side_effect=write_cad_geojson):
            for keep_handle in (False, True):
                result = self.run_tool(self.split, SOURCE=str(dxf), DIRECTORY=str(self.folder), KEEP_CAD_KEY=keep_handle)
                for filename in result["GEOJSONS"]:
                    name = Path(filename).stem
                    properties = json.loads(Path(filename).read_text())["features"][0]["properties"]
                    expected = {"FID", "RingNumber", "Location", "Color", "Remark"}
                    if keep_handle:
                        expected.add("EntityHandle")
                    if name == "Grout":
                        expected.add("SampleCode")
                        self.assertEqual((properties["RingNumber"], properties["Remark"]), ("0007", "原标注"))
                    else:
                        self.assertEqual((properties["RingNumber"], properties["Location"]), (None, "上行"))
                    self.assertEqual(set(properties), expected)

        geojson = dxf.with_suffix(".geojson")
        write_cad_geojson(dxf, geojson, self.feedback)
        result = self.run_tool(self.split, SOURCE=str(geojson), DIRECTORY=str(self.folder))
        grout = next(Path(p) for p in result["GEOJSONS"] if Path(p).stem == "Grout")
        props = json.loads(grout.read_text())["features"][0]["properties"]
        self.assertEqual(set(props), {"FID", "RingNumber", "Location", "Color", "Remark", "SampleCode"})
        self.assertEqual(props["Remark"], "原标注")

        old_properties = {k: value for k, value in first.items() if k not in {"Linetype", "ringnumber"}}
        old_properties.update(RingNumber="0007", Location="上行", Remark="业务备注", LineType="DASH")
        old = self.layer("Grout", "Point", [([0, 1], old_properties), ([0, 2], {**old_properties, "Remark": ""})])
        result = self.run_tool(self.export, LAYERS=[old], DIRECTORY=str(self.folder))
        features = json.loads((Path(result["RESULT"]) / "Grout.json").read_text())["features"]
        self.assertEqual(features[0]["properties"], {"RingNumber": "0007", "Location": "上行", "Remark": "业务备注",
                                                      "SampleCode": "G01", "LineType": "DASH"})
        self.assertEqual(features[1]["properties"]["Remark"], "原标注")

    def test_null_style_fields_round_trip_edit_and_numeric_export(self):
        src = self.folder / "styles.geojson"
        src.write_text(json.dumps({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"Layer": "Rail"},
             "geometry": {"type": "LineString", "coordinates": [[0, 0], [1, 0]]}},
            {"type": "Feature", "properties": {"Layer": "Pit"},
             "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}},
            {"type": "Feature", "properties": {"Layer": "CustomPipe"},
             "geometry": {"type": "LineString", "coordinates": [[0, 2], [1, 2]]}},
            {"type": "Feature", "properties": {"Layer": "CustomZone"},
             "geometry": {"type": "Polygon", "coordinates": [[[2, 0], [3, 0], [3, 1], [2, 0]]]}},
        ]}))
        result = self.run_tool(self.split, SOURCE=str(src), DIRECTORY=str(self.folder),
                               LINE_WIDTH=True, STYLE_FIELDS=True)
        loaded = {}
        for p in result["GEOJSONS"]:
            layer = QgsVectorLayer(p, Path(p).stem, "ogr")
            layer.setCrs(QgsCoordinateReferenceSystem())
            self.project.addMapLayer(layer)
            loaded[layer.name()] = layer
        self.assertIn("LineWidth", loaded["CustomPipe"].fields().names())
        self.assertIn("Opacity", loaded["CustomZone"].fields().names())
        self.run_tool(self.fill, INPUT=loaded["Rail"], EDIT_INPUT=True, PASTE="FID\tLineWidth\n1\t2.5")
        self.run_tool(self.fill, INPUT=loaded["Pit"], EDIT_INPUT=True, PASTE="FID\tOpacity\n1\t0.65")
        self.run_tool(self.fill, INPUT=loaded["CustomPipe"], EDIT_INPUT=True, PASTE="FID\tLineWidth\n1\t0")
        exported = self.run_tool(self.export, LAYERS=[loaded["Rail"], loaded["Pit"], loaded["CustomPipe"]],
                                 DIRECTORY=str(self.folder))
        out = Path(exported["RESULT"])
        rail_props = json.loads((out / "Rail.json").read_text())["features"][0]["properties"]
        pit_props = json.loads((out / "Pit.json").read_text())["features"][0]["properties"]
        pipe_props = json.loads((out / "CustomPipe.json").read_text())["features"][0]["properties"]
        self.assertIs(type(rail_props["LineWidth"]), float)
        self.assertEqual(rail_props["LineWidth"], 2.5)
        self.assertIs(type(pit_props["Opacity"]), float)
        self.assertEqual(pit_props["Opacity"], 0.65)
        self.assertIs(type(pipe_props["LineWidth"]), float)
        self.assertEqual(pipe_props["LineWidth"], 0.0)

        bad = self.layer("BadRoad", "LineString", [([[0, 0], [1, 0]], {"FID": 1, "LineWidth": "wide"})])
        with self.assertRaisesRegex(QgsProcessingException, "LineWidth 应为数值"):
            self.run_tool(self.export, LAYERS=[bad], DIRECTORY=str(self.folder))

    def test_opacity_precision_and_null_renderer_safety(self):
        layer = self.layer("Pit", "Polygon", [
            ([[[0, 0], [1, 0], [1, 1], [0, 0]]], {"FID": 1, "Color": "#F6C693", "Opacity": 0.29}),
            ([[[2, 0], [3, 0], [3, 1], [2, 0]]], {"FID": 2, "Color": "#80B5D5", "Opacity": 0.57}),
        ])
        rows, _ = self.style_module.layer_rows(layer)
        self.assertEqual([r[5] for r in rows], [29.0, 57.0])
        parent = QMainWindow()
        dialog = self.style.create().createCustomParametersWidget(parent)
        panel = dialog.mainWidget()
        panel.setParameters({"INPUT": layer.id()})
        self.assertEqual(panel.changes(), {})
        panel.table.item(0, 4).setData(Qt.ItemDataRole.EditRole, 29.0)
        self.assertEqual(panel.changes(), {})
        layer.setRenderer(None)
        cmd = self.style_module.ApplyRenderer(layer, self.style_module.platform_renderer(layer, True))
        cmd.redo()
        self.assertIsNotNone(layer.renderer())
        cmd.undo()

    def test_case_insensitive_fid_linewidth_and_custom_outline_names(self):
        import layer_names

        self.assertEqual(layer_names.module_name("StationOutline"), "Station")
        self.assertEqual(layer_names.module_name("Building_Outline"), "Building")
        self.assertEqual(layer_names.module_name("SiteOutline"), "SiteOutline")
        src = self.folder / "case.geojson"
        src.write_text(json.dumps({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"Layer": "Road", "fid": 12, "linewidth": 3.5},
             "geometry": {"type": "LineString", "coordinates": [[0, 0], [1, 0]]}},
            {"type": "Feature", "properties": {"Layer": "SiteOutline", "FID": 1},
             "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}},
            {"type": "Feature", "properties": {"Layer": "Site", "FID": 2},
             "geometry": {"type": "Polygon", "coordinates": [[[2, 0], [3, 0], [3, 1], [2, 0]]]}},
        ]}))
        result = self.run_tool(self.split, SOURCE=str(src), DIRECTORY=str(self.folder))
        by_stem = {Path(p).stem: json.loads(Path(p).read_text())["features"][0]["properties"] for p in result["GEOJSONS"]}
        self.assertEqual(set(by_stem), {"Road", "SiteOutline", "Site"})
        self.assertEqual(by_stem["Road"]["FID"], 12)
        self.assertEqual(by_stem["Road"]["LineWidth"], 3.5)

    def test_fill_validation_strip_color_ordered_keys_and_single_section_status(self):
        layer = self.layer("RingNumber", "Point", [
            ([i, 0], {"FID": i, "PointCode": f"P{i}", "RingNumber": "", "Location": "", "Color": ""})
            for i in range(1, 4)
        ])
        layer.setCustomProperty(self.fill.SECTION_RANGES, [{"section": 1, "first": 1, "last": 3, "needs_review": False}])
        with self.assertRaisesRegex(QgsProcessingException, "色号"):
            self.run_tool(self.fill, INPUT=layer, EDIT_INPUT=True, PASTE="FID\tColor\n1\tred")
        with self.assertRaisesRegex(QgsProcessingException, "匹配编号字段 PointCode"):
            self.run_tool(self.fill, INPUT=layer, ORDERED=True, EDIT_INPUT=True,
                          PASTE="RingNumber\tPointCode\n001\tX1\n002\tX2\n003\tX3")
        self.run_tool(self.fill, INPUT=layer, EDIT_INPUT=True,
                      PASTE="FID\tRingNumber\tColor\n1\t 0018 \t #112233 ")
        first = next(f for f in layer.getFeatures() if f["FID"] == 1)
        self.assertEqual((first["RingNumber"], first["Color"]), ("0018", "#112233"))

        parent = QMainWindow()
        dialog = self.fill.create().createCustomParametersWidget(parent)
        panel = dialog.mainWidget()
        panel.setParameters({"INPUT": layer.id(), "ORDERED": True, "FIRST_FID": 5, "PASTE": "RingNumber\n001\n002"})
        panel.update_status()
        self.assertIn("未落在同一个区段内", panel.status.text())

    def test_real_ascii_dxf_bom_encoding_and_rail_ordering(self):
        dxf = self.folder / "sample.dxf"
        lines = [
            "0", "SECTION", "2", "HEADER",
            "9", "$ACADVER", "1", "AC1021",
            "0", "ENDSEC",
            "0", "SECTION", "2", "ENTITIES",
            "0", "LINE", "5", "101", "8", "Rail",
            "10", "0.0", "20", "0.0", "30", "0.0",
            "11", "20.0", "21", "0.0", "31", "0.0",
            "0", "POINT", "5", "102", "8", "RingNumber",
            "10", "15.0", "20", "0.0", "30", "0.0",
            "0", "POINT", "5", "103", "8", "RingNumber",
            "10", "5.0", "20", "0.0", "30", "0.0",
            "0", "POINT", "5", "104", "8", "RingNumber",
            "10", "10.0", "20", "0.0", "30", "0.0",
            "0", "TEXT", "5", "105", "8", "Annotation",
            "10", "2.0", "20", "3.0", "30", "0.0", "40", "1.0", "1", "地铁车站",
            "0", "ENDSEC", "0", "EOF",
        ]
        dxf.write_bytes(b"\xef\xbb\xbf" + ("\n".join(lines) + "\n").encode("utf-8"))
        result = self.run_tool(self.split, SOURCE=str(dxf), DIRECTORY=str(self.folder))
        by_stem = {Path(p).stem: json.loads(Path(p).read_text(encoding="utf-8")) for p in result["GEOJSONS"]}
        self.assertEqual([f["geometry"]["coordinates"][:2] for f in by_stem["RingNumber"]["features"]],
                         [[5.0, 0.0], [10.0, 0.0], [15.0, 0.0]])
        self.assertEqual(by_stem["RingNumber"]["budiantu_fid_ranges"],
                         [{"section": 1, "first": 1, "last": 3, "needs_review": False}])
        self.assertEqual(by_stem["Annotation"]["features"][0]["properties"]["Remark"], "地铁车站")

    def test_packaged_plugin_shell_version_and_layer_rename(self):
        import subprocess, sys, zipfile

        dist = self.folder / "dist"
        subprocess.run([sys.executable, str(ROOT / "packaging" / "build_plugin.py"), "--output", str(dist)],
                       check=True, capture_output=True)
        archive, = dist.glob("cad_to_gis_layout_maps.*.zip")
        unpack = self.folder / "unpacked"
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(unpack)
        sys.path.insert(0, str(unpack))
        self.addCleanup(lambda: sys.path.remove(str(unpack)) if str(unpack) in sys.path else None)
        for mod in [m for m in list(sys.modules) if m == "cad_to_gis_layout_maps" or m.startswith("cad_to_gis_layout_maps.")]:
            sys.modules.pop(mod, None)
        import cad_to_gis_layout_maps as pkg

        with patch.object(pkg.Qgis, "QGIS_VERSION_INT", 34400):
            stub = pkg.classFactory(None)
            self.assertIn("版本过低", stub.message)

        plugin = pkg.classFactory(None)
        work = self.folder / "布点图_20261212_120000_abcd1234" / "按图层拆分"
        work.mkdir(parents=True)
        line_path = work / "StationOutline.geojson"
        line_path.write_text(json.dumps({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"FID": 1}, "geometry": {"type": "LineString", "coordinates": [[0, 0], [1, 0]]}}
        ]}))
        area_path = work / "Station.geojson"
        area_path.write_text(json.dumps({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"FID": 2}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}}
        ]}))
        line_layer = QgsVectorLayer(str(line_path), "StationOutline", "ogr")
        self.project.addMapLayer(line_layer)
        plugin.initGui()
        self.addCleanup(plugin.unload)
        self.assertEqual(line_layer.name(), "Station")
        area_layer = QgsVectorLayer(str(area_path), "Station", "ogr")
        self.project.addMapLayer(area_layer)
        self.assertEqual(line_layer.name(), "StationOutline")
        self.project.removeMapLayer(area_layer.id())
        self.assertEqual(line_layer.name(), "Station")

        from cad_to_gis_layout_maps.export import ExportPlotLayers
        parent = QMainWindow()
        dialog = ExportPlotLayers().create().createCustomParametersWidget(parent)
        self.assertIsNotNone(dialog)
        dialog.close()


if __name__ == "__main__":
    unittest.main()
