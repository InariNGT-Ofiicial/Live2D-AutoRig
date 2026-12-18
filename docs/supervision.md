# 一张画，两条制作路线

[首页](../README.md) · [准备环境](../README.md#准备环境) · [连接模型](../README.md#连接模型) · [制作与排查](workflow.md)

**先问一句，画面里什么必须保持不动？** 画一位坐在窗边的角色，做动态画时，手肘压住窗台的地方要稳住，主要拆出能随风移动的发梢和窗帘。做可驱动的角色模型时，头转过去也要能眨眼、说话，得把眼睑、眼球、嘴和颈部藏住的部分分别补出来。

先请创作者选定适合当前用途的原画。保留原件。下面两套 PowerShell 起步命令选一套，在同一窗口继续走[粗图监制](#粗图监制)。`$py` 见[环境配置](../README.md#准备环境)。示例中的在线选项可能计费，手头已有部件或不外发素材可走[离线步骤](#离线使用)。

## 动态画

保留原构图、透视和姿势。先画出移走活动层后的底图，再从后往前列出会动的东西。只要窗帘移动就会露出墙面，底图就要把这段墙画全。

```powershell
$job = @("--image", "inputs/scene.png", "--route", "illustration", "--out", "build/scene",
         "--intent", "镜头锁定，云缓慢漂动，吊坠绕绳头轻摆。保留山体和水面。")
& $py -X utf8 autorig.py @job --llm --stop-after plan
```

`nb3/plan.json` 中每层写 `name`、`box`、`reason` 和 `prompt`。固定层省略 `motion`。需要整幅底图时把它放在最底层，名为 `background`，覆盖全图，这一层的 RGBA 允许全不透明。吊坠这层可以这样写。

```json
{
  "name": "pendulum",
  "box": [0, 0, 1000, 1000],
  "reason": "绳头固定，吊坠与绳子一起摆动。",
  "prompt": "保留绳和菱形吊坠，去掉山体边线，按原位置输出透明分件。",
  "motion": {"angle": 8, "pivot": [0.5, 0], "cycles": 2}
}
```

`dx`、`dy` 分别按画布宽、高的千分比指定左右和上下振幅，向右、向下为正。`angle` 用度数，顺时针为正。`pivot` 位于分件可见边界内，左上角为 `[0, 0]`，默认居中。`cycles` 是六秒内往复的次数，取 1 至 12 的整数。至少一层有非零运动。此处是整层平移和旋转，发束弯曲、遮罩切换等复杂表演还需单独制作。

## 角色模型

选定常用机位和一张神态准确的中性参考图。以最大动作决定补画范围。肩带随身体，马尾随头，分开后两边都要有足够的余量。

```powershell
$job = @("--image", "inputs/neutral.png", "--route", "character", "--out", "build/character",
         "--intent", "半身直播。转头、眨眼、说话，检查马尾摆开后的两侧肩线。")
& $py -X utf8 autorig.py @job --llm --stop-after plan
```

核对[角色分件方案](../README.md#先看方案再拆层)里的层序、挂接、网格、支点和物理。把角色自己的左右和画面左右分开写。正面立绘的角色右肩通常在画面左侧。

## 粗图监制

1. 先读 `nb3/plan.json` 和 `nb3/requests.json`，确认裁切框、层数、用量。`--nb3` 每缺一层请求一次，原始回件留在 `nb3/parts/`。
2. 先在本机做一次粗回拼。`--focus` 是可选的原画局部框，顺序为左、上、右、下，数值相对**整张画布**取 0 到 1000。示例框对准合成图的吊坠右缘。换图时按实际位置修改或删掉这四个值和开关。
3. 再用 `--supervise` 把每个待审层的对照图交给视觉 LLM。每层一次，已写入的判断会复用。没有开启联网选项时，脚本只准备本地材料。

```powershell
& $py -X utf8 autorig.py @job --stop-after review --nb3 --max-requests 12 --focus 822 408 886 482
& $py -X utf8 autorig.py @job --stop-after review --supervise --max-reviews 12
```

在输出目录打开 `nb3/review/rough.png` 和 `boards/`。上排从左到右是原画裁片、深底分件、浅底分件。下排把同一处放大，依次看原画、单层和静止回拼。没有指定局部时，程序优先放大 Alpha 轮廓上的细小突出部。自动选框可能选到正常发丝，只用来提醒检查。

**肩上有毛刺，该改哪一层？** 先看原画有没有这条笔触，再用同一个全图框查肩、袖、肩带和头发。沿着轮廓从鬓发下方看到袖口。有时肩线外多出一圈半透明的肤色，有时遮挡物旁边的描线突然中断。如果发束单层干净、肩部单层已有残边，就只修肩部。反过来，残线跟着发束移动，就保留肩膀。若只有转头才露缝，检查补画余量和绑定。单张静帧证据不够时，留给人判断。

右下角的回拼用绿色衬底，让袖口和手臂之间的透明缺口更容易看清。`rough-coverage.json` 和 `after-coverage.json` 分别记录修前修后的回拼差异。有 `--focus` 时只统计选框内的像素。

| 提示 | 比对原画与回拼 | 值得放大看的位置 |
| --- | --- | --- |
| `missing` | Alpha 从至少 240 变为至多 15 | 袖口后露底、发束摆开后的空洞 |
| `extra` | Alpha 从至多 15 变为至少 28 | 轮廓外的细刺、肤色残边 |
| `contrast` | 两边 Alpha 都至少 240，任一 RGB 通道相差至少 64 | 底下还有实色时，突然中断或重复的描线 |

每类列出最大的 16 块连通区域，`box_px` 用原画像素坐标。审图指令会把相交区域换算成分件坐标，每类最多提示三处。遮挡补画、错位都可能产生差异，先看图再决定要不要修。

`nb3/review/decisions.json` 按原层序记录判断。`keep` 保留，`repair` 给出局部修补范围和要求，`manual` 转人工。`pending` 是尚未审阅。后两种状态都要处理完才能定稿。可以手工改正模型的判断，写清理由，保留文件头、层名和顺序。

## 局部精修

下面是一个合成测试。我们特意在吊坠右侧连了一根粉色细线。它和主体连在一起，容易漏过孤立碎点检查。图中局部由测试数据指定，用来验证对照与修补流程，不能据此估计视觉模型的检出率。

| 修前 | 修后 |
| --- | --- |
| [![单层和回拼图都能看到吊坠右缘伸出的粉色细刺](process/pendulum-before.png)](process/pendulum-before.png) | [![细刺消失，保留吊坠自身的浅色描边和山脊](process/pendulum-after.png)](process/pendulum-after.png) |

决定文件中的单层示例。注意这里的 `box` 相对**带补边的整张分件**取千分比，原点在左上角。请勿直接照抄画布上的 `--focus` 或只按下排放大图估算。

```json
{
  "name": "pendulum",
  "action": "repair",
  "reason": "画面右侧的粉色细线在吊坠单层与回拼中都可见，原画没有。",
  "box": [830, 431, 858, 464],
  "instruction": "清掉吊坠右侧多出的粉线，恢复透明边缘，保留原有橙色描边和尖角。"
}
```

手填或改过决定文件，先重跑一次不带联网选项的 `--stop-after review`。检查决定文件和 `before/`。手修时把等尺寸、同位置的整张 RGBA PNG 放进 `nb3/review/edits/`，沿用原始回件文件名，然后重跑本地审图。也可以在确认范围和费用后，单独发起 NB3 精修。

```powershell
& $py -X utf8 autorig.py @job --stop-after review --refine --max-requests 1
```

`--refine` 只请求缺少修件的 `repair` 层。手修版本优先。程序保留整张返回图，只把修补框内的 RGBA 拷入候选层，框外沿用粗件。该层按 `keep` 组装，避免原色回填把改动盖回去。返回尺寸不对、没有实际改动或边缘接不上时，检查回件，必要时改为手修。

对照 `before/`、`after/` 的同名图和整张 `after.png`。看放大细节，再退到成品尺寸检查神态与轮廓。修改决定或换手修件后重跑本地审图。改过原始回件，要先留存旧的 `review/`，再重新审图。

## 人工确认后交付

确认候选后任选一条。沿用上面同一份 `$job`。`--ref` 用对应的原图检查回拼，若只需结构检查可以省略。

```powershell
# 动态画。生成分层 PSD 和可暂停、拖动、回原位的 illustration.html
& $py -X utf8 autorig.py @job --accept-review --ref inputs/scene.png
```

需要原生动态画时，用上一步生成的 PSD 和相邻的 `portrait.psd.json` 在新目录导出。也可以一开始就在上面的命令加 `--native-loop`。原生导出需要 PSD2Live。

```powershell
& $py -X utf8 autorig.py --route illustration --psd build/scene/layers/portrait.psd --native-loop --out build/scene-native
```

打开 `illustration.psd2live` 可继续修改。用 Cubism 播放器加载 `scene/` 内的 `.model3.json`，播放 `Idle` 里的 `loop.motion3.json`。检查固定层、挂点、活动层移开后的底色和循环首尾。网页预览和原生动作需分别确认。

```powershell
# 角色模型。先检查 PSD、layers/rest.png 和 qa_gate/，再执行第二条。
& $py -X utf8 autorig.py @job --accept-review --ref inputs/neutral.png --stop-after psd
& $py -X utf8 autorig.py --route character --psd build/character/layers/portrait.psd --out build/rig
```

角色路线继续[选择头部动作](../README.md#选择头部动作)，在 `runtime_4k/` 上检查表情、斜向转头、发梢回摆和复位。对着目标宿主单独试一次面捕。两条路线都要复查最终 PSD，特别是应用过对齐和原色回填的层。

## 离线使用

- 在任一套起步命令中去掉 `--llm`，按 `nb3/instructions.txt` 和 `portrait.png` 制定方案。已有方案可换用 `--plan inputs/plan.json`，再运行一次 `--stop-after plan`。
- 按 `requests.json` 把回件放进 `nb3/parts/`。运行 `& $py -X utf8 autorig.py @job --stop-after review`。逐层看 `boards/` 里的 PNG 和同名说明，手填 `decisions.json`，需要时放入手修件，再运行同一命令生成候选。确认后按上节导出。
- 每次请求前核对权限和预算。默认 `--max-reviews 12` 只计审图，`--max-requests 48` 只计当次 NB3 粗拆或精修，首次 `--llm` 规划单独计。超出当次上限会暂停。中断后先核对已有文件和服务用量。
- 不同路线、原画或新计划各用新目录。已有分层 PSD 可直接走相应的 `--psd` 路径，跳过粗拆和监制。动态画的同名 `.psd.json` 还需 `"route": "illustration"` 和按层名索引的 `motion` 字典，如 `{"pendulum": {"angle": 8, "pivot": [0.5, 0], "cycles": 2}}`。
