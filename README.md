# Live2D AutoRig

从分层立绘生成可编辑的 PSD2Live 工程和 Live2D 运行包。脚本自动定位关节，绑定头颈、肩膀、眼口和发束，并导出表情、物理配置与 VTube Studio 参数映射。

[建模工作流](#建模工作流) · [演示角色](#演示角色的自动建模过程) · [选择输入](#选择输入) · [直接建模](#直接建模) · [转头与发梢回摆](#转头与发梢回摆) · [验证](#验证)

![演示角色从关节定位到表情驱动。左图标出耳根、流苏和颈部的旋转中心，中图将三角网格与贴图对齐，右图展示歪头笑眼。](docs/demo-rig.png)

## 建模工作流

| 环节 | 负责的模型 | 具体做法 |
| --- | --- | --- |
| 定妆 | **ImageGen 2.6** | 先确定角色的脸型、五官、发型和服饰，选定一张正面、中性表情的立绘，作为拆层和合成检查的共同基准。 |
| 拆层 | **Nano Banana 3（NB3）** | 将需要独立运动的头发、五官、服饰和配饰分别拆出，补画原先被遮挡的部分。[组装脚本](assemble_rgba.py)再对齐部件，生成分层 PSD 和图层信息文件。 |
| 绑骨与网格 | **通用模型** | 根据图层名称、位置和运动关系，设计骨骼层级、旋转中心和网格疏密，把规则写入脚本与配置。[AutoRig](autorig.py) 调用 PSD2Live 生成网格、绑定部件并写入关键形和物理参数。 |
| 动作参考（可选） | **视频模型** | 生成一段转头或点头的参考视频，观察头肩启动的先后、动作幅度和发梢回摆的时差，据此调整[绑定与物理配置](rig.json)。 |

**已有分层 PSD 和图层信息文件时，可以[直接建模](#直接建模)。** 本地脚本按已有配置执行绑骨和导出，无需在线调用上述模型。视频用于观察动作，脚本拟合转头形变时读取的是同一角色的[九向参考图](#转头拟合)。

## 演示角色的自动建模过程

演示角色采用了 Nano Banana 3 拆出的 **11 张透明部件图**，其中 6 张覆盖全画布，另外 5 张保留眼口细节。组装脚本把左右眼、刘海和配饰进一步拆开，得到 **38 层**的 1280 × 1280 PSD。搭配九向参考图和[默认配置](rig.json)导出后，Cubism Web 读取到 **40 个可绘制部件和 53 个参数**。

**为什么要把发夹和流苏拆开？** 转头时，发夹跟着头部走，流苏还要绕悬挂点独立摆动。因此[组装脚本](assemble_rgba.py#L224)把它们分成两层，再分别绑定。

1. **[定位关节](autorig.py#L38)**　脚本从图层边界算出 21 个旋转中心。流苏的旋转中心位于图层横向中点、距顶部 6% 的位置。这样流苏摆动时，上端仍靠近发饰。
2. **[绑定网格](autorig.py#L410)**　脚本把流苏、发饰和发束绑定到头部，让它们随头转动。中图左半显示实际三角网格，右半显示同一姿态的纹理。导出时嘴部多了上、下唇两条描边，所以可绘制部件比 PSD 图层多两个。
3. **[驱动笑眼](autorig.py#L601)**　右图把双眼开度设为 0、笑眼参数设为 1。模型隐藏眼白、虹膜和普通睫毛，显示两条弧形笑眼线，同时将嘴部开度设为 0.48。

仓库仅提供演示角色的静态示意图，未附原画、分层 PSD、模型工程或运行包。

## 选择输入

| 已有素材 | 起点 | 需要准备的内容 |
| --- | --- | --- |
| 分层 PSD | [直接建模](#直接建模) | 同名的 `.psd.json` 图层信息文件 |
| Nano Banana 3 等工具导出的部件图 | [部件组装](#部件组装) | 透明 PNG 或带底色的 JPG，按预设对齐 |
| 单张立绘，选择本地拆层 | [本地拆层](#本地拆层) | 本地 See-through 推理环境及两套 NF4 权重 |
| 同一角色的九向参考图 | [转头拟合](#转头拟合) | 方形 PSD 及与其对应的 3×3 拼图 |

请自行准备角色素材和编辑器。只有使用 See-through 本地拆层时才需要它的推理权重。浏览器预览需要兼容的 Web 运行库。

## 直接建模

已测试 Windows、Python 3.12 与 PSD2Live 3.6.7。以下为 PowerShell 命令。在仓库根目录运行，将编辑器路径替换为本机实际位置。

```powershell
py -3.12 -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements.txt
$env:PSD2LIVE_EXE = "C:\Tools\PSD2Live\PSD2Live.exe"
& $py -X utf8 autorig.py --psd .\inputs\avatar.psd --out .\build\avatar
```

每次构建指定一个空目录或新目录。脚本会启动使用临时配置的本机编辑器进程，导出后关闭该进程。也可以用 `--editor` 指定可执行文件。

| 输出 | 用途 |
| --- | --- |
| `avatar.psd2live` | 在 PSD2Live 中继续调整绑定 |
| `runtime_4k/` | 包含 `.model3.json`、`.moc3`、纹理及关联配置，迁移时复制整个目录 |
| `qa_gate/` | 图层边界、碎片统计、静止姿态合成及可选的差异图 |
| `summary.json` | 检查实际纹理尺寸、物理组数、绑定情况和可选步骤的诊断信息 |
| `SHA256SUMS.json` | 运行包逐文件大小及 SHA-256 |

### 图层要求

输入 `avatar.psd` 旁边应有 `avatar.psd.json`。单图拆层和两种组装脚本会生成这对文件。手工准备时，按画布坐标记录每个图层的外接矩形和深度。以下片段只示范一个部件。

```json
{
  "frame_size": [1280, 1280],
  "parts": {
    "face": {"tag": "face", "xyxy": [420, 300, 860, 880], "depth_median": 0.55}
  }
}
```

使用顶层像素图层并保持图层名称唯一。默认检查至少 10 层、图层有名称、信息文件覆盖所有图层且画布尺寸一致。绑定按名称识别部位。常用名称如下。

| 部位 | 图层名称 |
| --- | --- |
| 身体 | `face`、`neck`、`neckwear`、`topwear`、`jacket_l`、`jacket_r`、`tie` |
| 眼口 | `eyewhite-l`、`irides-l`、`eyelash-l`、`eyebrow-l` 及对应 `-r`，另有 `nose`、`mouth`、`lip_closed` |
| 头发 | `front hair`、`back hair`、`bang_l`、`bang_c`、`bang_r`、`side_hair_l`、`side_hair_r`、`ahoge` |

单独执行图层检查时可指定与 PSD 同构图的中性参考图。提供 `--ref` 后默认要求 RGB 平均绝对误差不超过 8，省略时只做结构检查。检查结果不代替转头时的遮挡和变形检查。

```powershell
& $py -X utf8 qa.py --psd inputs/avatar.psd --ref inputs/neutral.png --out build/check
```

### 本地拆层

[decompose.py](decompose.py) 调用已有 See-through 仓库中的 `inference/scripts/inference_psd_quantized.py`。单独准备该项目的推理环境，并在权重目录下放置 `seethroughv0.0.2_layerdiff3d_nf4` 和 `seethroughv0.0.1_marigold_nf4` 两个子目录。脚本使用本地权重并设置 `HF_HUB_OFFLINE=1`。

```powershell
& $py -X utf8 autorig.py --image inputs/portrait.png --see-through ../see-through --models ../models --see-python ../see-env/Scripts/python.exe --out build/from-image
```

### 部件组装

两套脚本都从已有部件图生成 `portrait.psd` 和 `portrait.psd.json`。它们使用固定的 1280×1280 半身构图，换角色时先校正眼口区域、刘海分区和服饰位置。脚本不含在线生成服务或密钥。

- [透明部件预设](assemble_rgba.py) 读取 11 张 RGBA 图。全画布文件为 `nb3_01_back_hair.png`、`nb3_02_topwear_body.png`、`nb3_03_neck_shoulders.png`、`nb3_05_face_clean.png`、`nb3_06_front_hair.png`、`nb3_07_ears_pins_tie.png`。五张局部图为 `nb3_08_eyewhite_v2.png`、`nb3_09_irides.png`、`nb3_10_eyelashes.png`、`nb3_11_eyebrows.png`、`nb3_12_mouth_open.png`。裁切区见 `EYE_RECT` 和 `MOUTH_RECT`。
- [底色部件预设](assemble_keyed.py) 用已有模板 PSD 保留服饰、配饰和部分五官。绿底图为 `front_hair.jpg`、`back_hair.jpg` 和 `eyewhite.jpg`。白底图为 `face.jpg`、`neck.jpg`、`irides.jpg`、`eyelashes.jpg`、`eyebrows.jpg` 和 `mouth_open.jpg`。底模所需图层见脚本中的 `required`。

```powershell
& $py -X utf8 assemble_rgba.py --ref inputs/neutral.png --layers inputs/rgba --out build/rgba
& $py -X utf8 assemble_keyed.py --base inputs/template.psd --ref inputs/neutral.png --layers inputs/keyed --out build/keyed
& $py -X utf8 autorig.py --psd build/rgba/portrait.psd --out build/rig
```

### 转头拟合

拼图从左到右对应 X 轴 −30、0、+30，从上到下对应 Y 轴 +30、0、−30。中间一格为正面。每格保持相同取景，`--size` 等于方形 PSD 的边长。脚本以躯干配准九个姿态，构造 8×8 网格，并检查三角形翻折。

```powershell
& $py -X utf8 fit_grid.py --grid inputs/poses.png --size 1280 --out build/flow
& $py -X utf8 autorig.py --psd inputs/avatar.psd --flow build/flow/flow.json --out build/turn
```

复制 [rig.json](rig.json) 并用 `--overrides` 传入修改版，可以调整头转幅度、肩颈联动、各发束摆动和附加表情。对称拟合会削弱不对称发型的差异，需查看极位和回正效果。

## 转头与发梢回摆

![演示角色在横向转头参数为负三十、零和正三十时的头部控制网格。下图记录转头后 1.5 秒内发根和发梢的参数变化。](docs/demo-response.png)

固定 `ParamAngleY = 0`，只把 `ParamAngleX` 依次设为 −30、0、+30。对照上排三张图，能看到眉心上方的控制点随额头左右移动。这里叠加的是头部变形器的控制网格，首图的三角形则属于各个可绘制部件。

[光流拟合](fit_grid.py#L120)先对齐躯干，再估计每个姿态相对正面的位移。脚本将位移采样到 9 × 9 个控制点上，组成 8 × 8 个格子。[写入关键形](autorig.py#L145)时，脚本把位移乘以[默认倍率 0.92](rig.json#L4)。演示角色的九个姿态都通过了[网格翻折检查](fit_grid.py#L32)。

**为什么发梢还在摆动？** [两段式物理绑定](autorig.py#L1252)用第一段控制发根旋转，第二段控制发梢弯曲，两者可以在不同时间回正。

下方曲线来自同一束头发的两个物理参数。测试时先将 `ParamAngleX` 保持在 −30，稳定后瞬间切到 +30，再以每秒 60 步计算 1.5 秒。发梢参数在第 18 步（约 0.30 秒）穿过零点，此时发根参数仍为 −0.106。

## 验证

离线回归测试不需要编辑器或角色素材。

```powershell
& $py -X utf8 -m unittest -v
```

可选的 [preview.py](preview.py) 使用 Playwright 加载导出的模型，在本地生成姿态对照图。将自行取得的兼容 Web 运行库 `live2dcubismcore.min.js`、`pixi.min.js`、`cubism4.colors.min.js` 放在 `vendor/`。已有 Chromium 可用 `--chrome` 指定路径。

```powershell
& $py -m pip install playwright
& $py -m playwright install chromium
& $py -X utf8 preview.py --build build/avatar --vendor vendor
```

本次以 22、36、38 层 PSD 验证了编辑器导出，另用 36、38 层模型验证了 Cubism Web 加载。单图入口沿用已有本地拆层流程，本次从其已有 PSD 输出开始复测。VTube Studio 的实机跟踪和其他角色的画面效果需要另行确认。
