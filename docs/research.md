# 九向绑定、甩发与口型回归

需要从审图和分件开始时，先看[制作工作流](workflow.md)。若整段回放中发现局部问题，可以[单独检查俯仰、弯曲、落地与贴图覆盖](rig-lab.md)，再用本页的同动作回放复测。

已有模型可直接从第 2 节开始。新角色可先在合成样例上跑完整流程。所有命令在仓库根目录运行，每次指定新的输出目录。沿用 [Python 3.12 和 PSD2Live 环境](../README.md#准备环境)，浏览器复测还需要 [Playwright、Chromium 和三份本地 JS 库](../README.md#验证)。只有录制视频需要 FFmpeg。

## 1. 从分层 PSD 生成九向绑定

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -X utf8 tools/reproduce.py --portrait-out build/fixture
$base = "build/fixture/spherical-xy"
```

上面用几何图形和本地模拟接口合成 45 层测试图，通过真实编辑器生成可编辑工程和运行包。换成自己的分层 PSD 和同名的 `.psd.json` 时改用下面两行。只测动作文件可直接执行 `& $py stress.py --out build/motion`，此时只需 Python 和 NumPy，横转限于 ±30，不会产生模型实测结果。

```powershell
& $py -X utf8 autorig.py --psd inputs/portrait.psd --head-mode spherical-xy --out build/xy
$base = "build/xy"
```

- `spherical-xy` 在 `ParamAngleX`、`ParamAngleY` 的 −30、0、30 组合上一起拟合脸缘、眼眉、鼻口和发片，单独保留侧倾。需要名为 `face` 的图层。先在 Z 固定为 0 时看远眼到脸缘的距离，再看四个斜角下的发根和眉心。
- 参数来自 [spherical_xy.json](../spherical_xy.json)。复制 [rig.json](../rig.json) 后，在副本中只添加需要覆盖的字段，使用 `--overrides` 指定副本。`feature_offsets` 的横向和纵向偏移分别以脸宽和脸高的千分之一计。`profile` 用比例调近远侧脸缘和发束，`crown` 控制发根跟随。每轮先只改一组。
- 分段重力用于标准竖向发片，如 `side_hair_l`、`bang_c`、`back hair`。根部跟头，越往下越受重力影响。保留已有关键轴，跳过旧式逐件 `physics` 配置。横向或向上的部件请继续显式规划支点和末端。查看 `summary.json` 中的 `diagnostics.spherical_xy_modules`、`segmented_gravity` 和 `suppressed_auto_lip_meshes`。九向模式保留嘴部原画，隐藏编辑器额外生成的两条易翻折描边。

## 2. 固定输入，先测一遍

```powershell
$model = (Get-ChildItem "$base/runtime_4k/*.model3.json" -File).FullName
& $py -X utf8 stress.py --model $model --vendor vendor --out build/before --strict
```

每个运行目录放一个角色。已有独立运行包时直接把 `$model` 设为对应的 `.model3.json`。可选 `--chrome` 指定浏览器。加 `--video` 录制带参数和发梢曲线的 MP4，可用 `--ffmpeg` 指定可执行文件。先静置 120 步，再按 60 Hz 连续推进 1,680 帧，科目间保持物理状态。脚本会缩放超出模型范围的输入，排除缺失通道和物理输出，调整记录在 `report.json` 的 `adaptation`。

| 时间 | 动作 | 观察位置 |
| --- | --- | --- |
| 0–3 秒 | 快速移视、双眨、单眼与半睁 | 虹膜重新出现时的边缘、重影和跳变 |
| 3–7 秒 | 极位转头与反向摆身 | 眼尾、发际线和颈部遮挡 |
| 7–18 秒 | 横甩、反甩、俯仰急停、连续换向 | 第 490、649、897 帧的方向和接缝，第 1079 帧的残余摆动 |
| 18–28 秒 | 五元音或口播，叠加转头、呼吸和眨眼 | 元音切换、闭口和露齿时机 |

帧号从 0 起算。`stress.motion3.json` 多一个第 28 秒的结束采样点。在宿主中复播时开启模型物理，关掉额外的音量驱嘴和自动眨眼，音频从第 18 秒开始。

**发梢和接缝** 默认跟踪能识别的标准发束，接缝需要指定。按实际图层改写 [mapping.json](../examples/research/mapping.json)，前后两次都加 `--mapping inputs/mapping.json`。合成样例没有这些成对后发，直接省略映射。

- `hair` 每组指定一个或多个可绘制对象 ID 或唯一名称。取静止时最低的 6% 顶点，计算同姿态开启物理和关闭物理的横向位移差，再在组内取均值。左右可能互相抵消，排查单侧时请分别建组。单位为原画像素。
- `seams` 每项写成 `[左片, 右片, 高度比例]`。高度从画布顶向下量。间距为正表示两片的水平截面分离，负值表示包围区间重叠，空值表示该帧缺少可测截面。该指标只检查指定高度的网格边界，透明纹理、遮罩和层级仍需看回放。
- `samples.json` 保存逐帧对象和参数 ID。`--strict` 在出现非有限值、可见三角形翻面、指定接缝分离或缺测时返回非零，报告仍可查看。触及物理输出上下限单列为 `limits`，短暂触限和长时间卡在极位要分别看。没有配置接缝时，空列表表示未测。

## 3. 只改发片物理，再做同动作对比

```powershell
& $py -X utf8 hair_physics.py --model $model --project "$base/portrait.psd2live" --out build/variant
$next = (Get-ChildItem "build/variant/runtime/*.model3.json" -File).FullName
& $py -X utf8 stress.py --model $next --vendor vendor --out build/after --strict
& $py -X utf8 compare_stress.py build/before build/after --out build/change.json
```

`hair_physics.py` 为 60 Hz 的 AutoRig 发束链重设惯性输入和摆锤分段。只处理匹配的链，其他链保留。传入匹配的工程时，在隔离副本中更新并核对导出的物理、MOC3 和贴图。没有工程可省略 `--project`，此时只改运行包副本。脚本会复制模型所在的整个目录以保留表情与热键，请使用专用的运行目录。将 `runtime/` 作为复测对象，`editor/` 是工程验证导出。

默认匹配标准发束输出。需要限定范围时传入 `--roles inputs/roles.json`，例如 `{"ParamSideHairL":"side_l","ParamSideHairR":"side_r"}`。键为第一个输出 ID，双段第二个输出应追加 `Tail`。角色可用 `side`、`bang`、`inner`、`outer`、`sheet`、`front`、`rear`，左右按 `_l`、`_r` 区分俯仰方向。耳朵、发饰与头发保持独立，拆层时尤其检查挂饰内缘是否夹带耳毛。

对比工具核对动作曲线、画布、跟踪对象和映射。只比较同一角色，查看 `added` 和 `cleared` 的具体帧号，以及每组发梢的最大偏移和科目结束时的带符号偏移。回摆幅度需要结合方向、急停和发型判断。保留上一轮工程，只从验收过的副本继续。

## 4. 可选的口播与细节绑定

**口播输入** 默认依次驱动 A、E、I、U、O。可用 [vowels.json](../examples/research/vowels.json) 的格式给 `--cues` 提供相对口播起点的秒数，时间段不能重叠。加 `--wav inputs/voice.wav` 时用最长 10 秒的 PCM16 音频能量控制张口幅度。只有音频时使用 A 的口型，不推断音素。已有逐帧对齐结果时用 `--mouth-frames inputs/frames.json` 代替 `--cues`。每帧提供 `ParamMouthOpenY`、`ParamMouthForm` 和 `ParamMouthX`，60 Hz，最多 601 条。

**细节绑定** 先准备独立图层、遮罩和跟随关系。复制 [details.json](../examples/research/details.json)，将名字换为工程中的唯一图层名，删去不需要的组。脚本按指定的轴补关键形、设置透明度，保留已有几何和次级参数。它不会生成新图、修补误拆或自动设计嘴部网格。

```powershell
& $py -X utf8 detail_layers.py --project inputs/prepared.psd2live --recipe inputs/details.json --out build/detail
```

- `iris_cover` 是眨眼过渡层，完全闭眼和睁眼时隐藏。不要填入虹膜本体。
- `teeth` 是独立上齿层。只在张口 1、口形 0.45 的键上完全显示，E 和 I 的目标键保持隐藏。自定义口型需对应检查插值。
- `highlights` 每组三张左、中、右受光层。每个驱动写成 `[参数半幅, 权重]`，`bias` 微调中心。布料用宽而柔的亮部，金属用窄而亮的反光边，分别跟随身体和挂饰所在部位。先关掉其他高光层检查底色，再看三层交替时有无闪烁。

脚本输出新的工程和编辑器导出的 `runtime/`，如有宿主专用表情或热键请单独保留。Web 离线回放不能代替摄像头面捕验收。
