# Live2D AutoRig

从一张定妆图开始，`autorig.py` 可以调用 Nano Banana 3 拆层，组装分层 PSD，再用 PSD2Live 完成绑骨、网格、表情、物理和运行包导出。已有部件图或分层 PSD 时，可以跳过在线拆层。

[定妆图拆层](#从定妆图开始) · [准备环境](#准备环境) · [选择输入](#选择输入) · [演示角色](#演示角色的自动建模过程) · [转头与发梢回摆](#转头与发梢回摆) · [复现测试](#验证)

![演示角色从关节定位到表情驱动。左图标出耳根、流苏和颈部的旋转中心，中图将三角网格与贴图对齐，右图展示歪头笑眼。](docs/demo-rig.png)

## 建模工作流

| 环节 | 负责的模型 | 具体做法 |
| --- | --- | --- |
| 定妆 | **ImageGen 2.6** | 先确定角色的脸型、五官、发型和服饰，选定一张正面、中性表情的立绘，作为拆层和合成检查的共同基准。 |
| 拆层 | **Nano Banana 3（NB3）** | [拆层脚本](nb3.py)按部位裁切参考图，分别请求头发、五官、服饰和配饰，并要求补画遮挡部分。[组装脚本](assemble_rgba.py)将透明部件放回原位，生成分层 PSD 和图层信息文件。 |
| 绑骨与网格 | **通用模型** | 根据图层名称、位置和运动关系，设计骨骼层级、旋转中心和网格疏密，把规则写入脚本与配置。[AutoRig](autorig.py) 调用 PSD2Live 生成网格、绑定部件并写入关键形和物理参数。 |
| 动作参考（可选） | **视频模型** | 生成一段转头或点头的参考视频，观察头肩启动的先后、动作幅度和发梢回摆的时差，据此调整[绑定与物理配置](rig.json)。 |

只有显式传入 `--nb3` 才会向配置的服务发送图片。定妆图和可选的视频参考由使用者提供，绑骨和网格规则已写入本地脚本与配置。

## 演示角色的自动建模过程

演示角色采用了 Nano Banana 3 拆出的 **11 张透明部件图**，其中 6 张覆盖全画布，另外 5 张保留眼口细节。组装脚本把左右眼、刘海和配饰进一步拆开，得到 **38 层**的 1280 × 1280 PSD。搭配九向参考图和[默认配置](rig.json)导出后，Cubism Web 读取到 **40 个可绘制部件和 53 个参数**。

**为什么要把发夹和流苏拆开？** 转头时，发夹跟着头部走，流苏还要绕悬挂点独立摆动。因此[组装脚本](assemble_rgba.py#L224)把它们分成两层，再分别绑定。

1. **[定位关节](autorig.py#L37)**　脚本从图层边界算出 21 个旋转中心。流苏的旋转中心位于图层横向中点、距顶部 6% 的位置。这样流苏摆动时，上端仍靠近发饰。
2. **[绑定网格](autorig.py#L409)**　脚本把流苏、发饰和发束绑定到头部，让它们随头转动。中图左半显示实际三角网格，右半显示同一姿态的纹理。导出时嘴部多了上、下唇两条描边，所以可绘制部件比 PSD 图层多两个。
3. **[驱动笑眼](autorig.py#L600)**　右图把双眼开度设为 0、笑眼参数设为 1。模型隐藏眼白、虹膜和普通睫毛，显示两条弧形笑眼线，同时将嘴部开度设为 0.48。

仓库仅提供演示角色的静态示意图，未附原画、分层 PSD、模型工程或运行包。

## 选择输入

| 已有素材 | 起点 | 需要准备的内容 |
| --- | --- | --- |
| 一张正面定妆图 | [拆层并建模](#从定妆图开始) | 方形半身立绘。在线生成部件时需兼容的 NB3 接口和密钥 |
| Nano Banana 3 部件图 | [部件组装](#部件组装) | 定妆参考图和对齐的透明 PNG，或带底色的 JPG 与模板 PSD |
| 分层 PSD | [直接建模](#直接建模) | 同名的 `.psd.json` 图层信息文件 |

三种输入都可以额外提供同一角色的 3×3 九向参考图，用于[转头拟合](#转头拟合)。视频仅供观察动作节奏。浏览器预览另需兼容的 Web 运行库。

## 准备环境

在 Windows x64 安装 Python 3.12，在仓库根目录打开 PowerShell。完整导出需要 [PSD2Live 3.6.7](https://github.com/tsunehimatoi/psd2live/releases/tag/v3.6.7)，解压 Windows x64 便携包后将下面的路径改为实际位置。仅规划拆层或组装 PSD 时可以跳过编辑器。

```powershell
py -3.12 -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements.txt
$env:PSD2LIVE_EXE = "C:\Tools\PSD2Live\PSD2Live.exe"
```

若 `py -3.12` 未识别已安装的解释器，请改用 `& "你的 Python 3.12 安装目录\python.exe" -m venv .venv`。

## 从定妆图开始

把正面半身立绘放在 `inputs/neutral.png`。当前预设将方图统一缩放到 1280 × 1280，使用固定的眼口裁切区、发束分区和饰品位置。**先检查构图**，尤其是非对称发型、不同服装或没有发饰的角色。换构图时需要调整 [RGBA 预设](assemble_rgba.py) 和[拆层任务](nb3.py)。

### 离线检查

```powershell
& $py -X utf8 autorig.py --image inputs/neutral.png --stop-after plan --out build/portrait
```

打开 `build/portrait/nb3/`。检查 `full.png`、`eyes.png` 和 `mouth.png` 是否对齐。`plan.json` 列出 11 个任务的输入、提示词和输出文件名。此步无需密钥，不发出模型请求。

### 在线拆层并导出

配置能调用 `Nano-Banana-3` 的兼容接口。脚本在 `NB3_BASE_URL` 后追加 `/chat/completions`，请求包含文字和内嵌 PNG。服务应在 `choices[0].message.content` 或 `message.images` 中返回一张带透明通道的 `data:image/png;base64,...`。仅返回下载链接的接口无法直接使用。

**首次运行会将 6 份全图、4 份眼部裁切和 1 份口部裁切分别发送给你配置的服务，最多 11 次请求，可能计费。** 请使用有权上传的图像。以下命令可单独执行，也可沿用离线检查时的目录。

```powershell
$env:NB3_BASE_URL = Read-Host "输入兼容接口的 HTTPS 基址（含 /v1）"
$secret = Read-Host "输入 NB3 密钥" -AsSecureString
$env:NB3_API_KEY = [System.Net.NetworkCredential]::new("", $secret).Password
try {
    & $py -X utf8 autorig.py --image inputs/neutral.png --nb3 --out build/portrait
} finally {
    Remove-Item Env:NB3_API_KEY -ErrorAction SilentlyContinue
}
```

脚本逐张检查透明通道和宽高比，将有效结果保存到 `nb3/parts/`。组装后可查看 `layers/layers.jpg`、`layers/portrait.psd` 和 `layers/portrait.psd.json`。完整导出会在同一输出目录生成 `portrait.psd2live` 和 `runtime_4k/`。

- **只拆层和组装**　加上 `--stop-after psd`，检查 PSD 后可用 `--psd build/portrait/layers/portrait.psd --out build/rig` 继续建模。
- **中断后续跑**　拆层中断时不会自动重试。核对服务端计费后，以同一张图和同一输出目录重跑，已通过检查的部件会复用。更换输入或任务时请换目录。已生成 PSD 时直接从 PSD 继续。
- **自行提供部件**　按 `plan.json` 把 11 张 PNG 放入 `nb3/parts/`，去掉 `--nb3` 再运行。缺件会报错，不会联网补图。

## 直接建模

[准备环境](#准备环境)后，将分层文件 `avatar.psd` 和图层信息文件 `avatar.psd.json` 放入 `inputs/`。手里只有部件图时，先跳到[部件组装](#部件组装)。

```powershell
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

输入 `avatar.psd` 旁边应有 `avatar.psd.json`。两种部件组装脚本都会生成这对文件。手工准备时，按画布坐标记录每个图层的外接矩形和深度。以下片段只示范一个部件。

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

## 部件组装

两套组装脚本都从已有部件图生成 `portrait.psd` 和 `portrait.psd.json`。它们使用固定的 1280×1280 半身构图，换角色时先校正眼口区域、刘海分区和服饰位置。单独运行组装脚本无需密钥。

- [透明部件预设](assemble_rgba.py) 读取 11 张 RGBA 图。全画布文件为 `nb3_01_back_hair.png`、`nb3_02_topwear_body.png`、`nb3_03_neck_shoulders.png`、`nb3_05_face_clean.png`、`nb3_06_front_hair.png`、`nb3_07_ears_pins_tie.png`。五张局部图为 `nb3_08_eyewhite_v2.png`、`nb3_09_irides.png`、`nb3_10_eyelashes.png`、`nb3_11_eyebrows.png`、`nb3_12_mouth_open.png`。裁切区见 `EYE_RECT` 和 `MOUTH_RECT`。
- [底色部件预设](assemble_keyed.py) 用已有模板 PSD 保留服饰、配饰和部分五官。绿底图为 `front_hair.jpg`、`back_hair.jpg` 和 `eyewhite.jpg`。白底图为 `face.jpg`、`neck.jpg`、`irides.jpg`、`eyelashes.jpg`、`eyebrows.jpg` 和 `mouth_open.jpg`。底模所需图层见脚本中的 `required`。

[准备环境](#准备环境)后，按素材选择一组命令。

```powershell
# 透明 PNG（演示角色使用这条路径）
& $py -X utf8 assemble_rgba.py --ref inputs/neutral.png --layers inputs/rgba --out build/rgba
& $py -X utf8 autorig.py --psd build/rgba/portrait.psd --out build/rig-rgba
```

```powershell
# 带底色的 JPG 和模板 PSD
& $py -X utf8 assemble_keyed.py --base inputs/template.psd --ref inputs/neutral.png --layers inputs/keyed --out build/keyed
& $py -X utf8 autorig.py --psd build/keyed/portrait.psd --out build/rig-keyed
```

## 转头拟合

拼图从左到右对应 X 轴 −30、0、+30，从上到下对应 Y 轴 +30、0、−30。中间一格为正面。每格保持相同取景，`--size` 等于方形 PSD 的边长。脚本以躯干配准九个姿态，构造 8×8 网格，并检查三角形翻折。

```powershell
& $py -X utf8 fit_grid.py --grid inputs/poses.png --size 1280 --out build/flow
& $py -X utf8 autorig.py --psd inputs/avatar.psd --flow build/flow/flow.json --out build/turn
```

复制 [rig.json](rig.json) 并用 `--overrides` 传入修改版，可以调整头转幅度、肩颈联动、各发束摆动和附加表情。对称拟合会削弱不对称发型的差异，需查看极位和回正效果。

## 转头与发梢回摆

![演示角色在横向转头参数为负三十、零和正三十时的头部控制网格。下图记录转头后 1.5 秒内发根和发梢的参数变化。](docs/demo-response.png)

固定 `ParamAngleY = 0`，只把 `ParamAngleX` 依次设为 −30、0、+30。对照上排三张图，能看到眉心上方的控制点随额头左右移动。这里叠加的是头部变形器的控制网格，首图的三角形则属于各个可绘制部件。

[光流拟合](fit_grid.py#L120)先对齐躯干，再估计每个姿态相对正面的位移。脚本将位移采样到 9 × 9 个控制点上，组成 8 × 8 个格子。[写入关键形](autorig.py#L144)时，脚本把位移乘以[默认倍率 0.92](rig.json#L4)。演示角色的九个姿态都通过了[网格翻折检查](fit_grid.py#L32)。

**为什么发梢还在摆动？** [两段式物理绑定](autorig.py#L1251)用第一段控制发根旋转，第二段控制发梢弯曲，两者可以在不同时间回正。

下方曲线来自同一束头发的两个物理参数。测试时先将 `ParamAngleX` 保持在 −30，稳定后瞬间切到 +30，再以每秒 60 步计算 1.5 秒。发梢参数在第 18 步（约 0.30 秒）穿过零点，此时发根参数仍为 −0.106。

## 验证

离线回归测试不需要编辑器或角色素材。

```powershell
& $py -X utf8 -m unittest -v
```

完整复现测试可在 [GitHub Actions](https://github.com/InariNGT-Ofiicial/Live2D-AutoRig/actions/workflows/reproduce.yml) 手动运行。也可以设置好 `PSD2LIVE_EXE` 后在本机执行。

```powershell
& $py -X utf8 tools/reproduce.py
```

测试用合成图形和本机模拟接口核对 11 次请求的裁切与内容，再用真实 PSD2Live 检查组装、九向拟合、项目导出和运行包校验值。测试不调用收费模型，不使用演示角色原画，也无法验证在线服务的拆层画质。临时素材和输出会在测试结束后清理。

可选的 [preview.py](preview.py) 使用 Playwright 加载导出的模型，在本地生成姿态对照图。将自行取得的兼容 Web 运行库 `live2dcubismcore.min.js`、`pixi.min.js`、`cubism4.colors.min.js` 放在 `vendor/`。已有 Chromium 可用 `--chrome` 指定路径。

```powershell
& $py -m pip install playwright
& $py -m playwright install chromium
& $py -X utf8 preview.py --build build/avatar --vendor vendor
```

已用 36 层和 38 层 PSD 验证编辑器导出和 Cubism Web 加载。VTube Studio 的实机跟踪和其他角色的画面效果需要另行确认。
