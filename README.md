# CAD 转 GIS 布点图 · CAD to GIS Layout Maps

用 QGIS 将 CAD 图纸制作成监测布点图。按图层拆分 DXF 后，可用 Excel 回填测点属性，在地图上调整线和区块的样式，再逐层导出 JSON 文件，供支持 GIS 的外部 Web 平台导入。

[使用手册（含截图）](使用手册.md) · [QGIS 官方插件页](https://plugins.qgis.org/plugins/cad_to_gis_layout_maps/) · [问题反馈](https://github.com/rfhjjq/cad-to-gis-layout-maps/issues)

## 安装与打开

本仓库的 **1.0.24** 适用于 **QGIS 4.4.x**。

- **从插件管理器安装**　打开「插件 → 管理并安装插件 → 全部」，搜索 `CAD to GIS Layout Maps`，安装已发布的兼容版本。后续可在「可升级」中更新。
- **从 ZIP 安装**　已有插件安装包时，打开「插件 → 管理并安装插件 → 从 ZIP 安装」，选择 `cad_to_gis_layout_maps.1.0.24.zip`。也可以[从源码打包](#从源码打包)。

启用插件后，打开 **处理工具箱 → CAD 转 GIS 布点图**，即可看到 01～04 四个工具。

<details>
<summary>从旧版 budiantu_tools 迁移</summary>

先在插件管理器中卸载 `budiantu_tools`，再安装 `cad_to_gis_layout_maps`。如果已有 QGIS 模型引用手动添加的脚本，请保留这些脚本文件。

</details>

## 从 DXF 到监测布点图

新图从 01 开始。已有工作图层时，按需使用 02 或 03。属性和样式都已确认的图层可直接用 04 导出。

| 工具 | 操作 | 结果 |
| --- | --- | --- |
| 01 DXF 拆分与字段重组 | 选择按业务分层的 DXF，或选取已加载的点、线、面图层。 | 生成可编辑的 `.geojson` 工作图层，自动加载到 QGIS。 |
| 02 图层字段内容填充 | 导出 Excel 底稿，填好后连同表头一起粘贴，按 `FID` 等编号匹配。 | 在属性表中核对环号、位置等字段，确认后保存图层编辑。 |
| 03 图层要素样式配置 | 点击编号在地图上定位要素，逐条设置颜色、备注，有相应字段时可调整线宽和面填充不透明度。 | 在地图上预览样式，确认后保存图层编辑。 |
| 04 成果导出为 JSON | 勾选要上传的图层，指定输出文件夹，点击「导出 JSON」。 | 点击「打开成果目录」，即可查看各图层的 `.json` 文件。 |

**哪些文件要上传？** 以环号点、轨道线和基坑面为例，保留 01 生成的 `.geojson` 供后续编辑，将 04 导出的 `RingNumber.json`、`Rail.json` 和 `Pit.json` 上传到目标平台。导入前先核对平台支持的文件格式、字段和坐标系，导入后抽查点位和施工范围。

## 导出前核对

- **坐标系**　图层和 QGIS 工程应使用项目确认、平台接受的同一米制平面坐标系。01 的「源坐标系」只写入坐标系定义。需要转换坐标时，请在拆层前完成，并用已知点核对。
- **点序**　用 02 按连续 FID 粘贴前，先核对每段的首点、中间点、末点和编号方向。多区段图层每次粘贴一段。点序不确定时，按清单中的唯一编号匹配。
- **环号与位置**　Excel 中将 `RingNumber` 列设为文本，保留 `0018` 等前导零。上、下行都有 `0018` 时，用 `Location` 区分。若同一环号和位置对应不同坐标，04 会暂停导出并指出冲突要素。
- **线面同名**　同一模块同时有线和面时，线文件名会加上 `Outline`。例如车站面导出为 `Station.json`，车站线导出为 `StationOutline.json`。

字段对照表、Excel 回填示例、工具截图和平台预览步骤见[《使用手册》](使用手册.md)。

## 从源码打包

下载并解压仓库源码后，在项目根目录运行以下命令。

```sh
python3 packaging/build_plugin.py
```

生成的 `dist/cad_to_gis_layout_maps.1.0.24.zip` 可直接用于「从 ZIP 安装」。版本号、兼容范围和更新记录见[插件元数据](packaging/plugin/metadata.txt)。

发布新版时，先更新版本号和变更记录，验证安装包后再提交到 QGIS 插件仓库。[QGIS 插件审核流程](https://plugins.qgis.org/docs/approval)

## 反馈与许可证

请通过 [GitHub Issues](https://github.com/rfhjjq/cad-to-gis-layout-maps/issues) 或 `rfhjjq@gmail.com` 反馈问题，并附上 QGIS 版本、操作系统、工具编号和完整报错。

本项目采用 [GPL-2.0-or-later 许可证](LICENSE)。

## English summary

**CAD to GIS Layout Maps** provides four QGIS processing tools for preparing monitoring layout maps. Split DXF drawings into editable GeoJSON layers, fill attributes from Excel, style individual features, and export one JSON file per layer for import into external web platforms that support GIS.

In QGIS 4.4.x, open **Plugins → Manage and Install Plugins**, search for `CAD to GIS Layout Maps`, and install the compatible release. The four tools appear under **Processing Toolbox → CAD 转 GIS 布点图**.
