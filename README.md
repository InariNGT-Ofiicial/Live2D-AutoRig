# Live2D AutoRig

**从分层原画到可回放的 Live2D 模型。** AutoRig 把拆件、补画、绑定和动作复测做成可以单独使用的工具。v2 的直播模型工作流帮你找出转头时出错的图层，再用同一段动作检验修复效果。

[快速上手](#先试一次) · [v2 实操手册](docs/live.md) · [八千代制作全流程](docs/live-history.md) · [审美判断库](docs/decisions.md) · [作品展示](docs/showcase.md)

![月见八千代 B03 头肩实机回放，转头、移开视线、眨眼与刘海回摆](docs/live/yachiyo-turn.gif)

**月见八千代 B03**　看视线先转向一侧，头部随后跟上。急停时，留意眼中高光和额前几束刘海怎样回到原位。[查看从原画到半身封档的制作取舍](docs/live-history.md)

## v2 新增了什么

在八千代的转头试验中，**57 道试模题里有 19 道只在运动途中看得出差异**，其中包含刻意构造的反例。只看正脸和最大侧转会错过这些问题。v2 把检查提前到拆件阶段，修改后再用完全相同的输入回放。

| 制作问题 | v2 的处理方法 | 入口 |
| --- | --- | --- |
| 耳前短发转到侧面，应该保留还是藏起来？ | 按症状查 **57 条手工审美判断**与 **14 条工程案例**，对读原片时间点、试验、反例和撤回条件。 | [`rules` · `plan`](docs/live.md#从问题找到试验) |
| 刘海移开后，为什么底下还有一根？ | 盘点隐藏层，核对根尖连通、轮廓归属与重描。错开上层检查补底。严格绑定入口会拦下未解决的冲突。 | [`inventory` · `audit` · `bind`](docs/live.md#材料与层间审计) |
| 参考视频忽快忽慢，怎样复现转头节奏？ | 人工标注关键姿态，双向跟踪特征点，按原时间戳求解已标定通道，输出 **60 Hz** 动作。跟踪分歧和参数越界分开报告。 | [`solve`](docs/live.md#参考动作求解) |
| 发根要贴住发簪，发梢又要能摆动，怎么兼顾？ | 用父网格三角形内的挂点带动发根，向发梢递减跟随权重，保留末端自由度。检查相邻姿态之间是否翻面。 | [`attach`](docs/live.md#让根部跟随真实挂点) |
| 修完以后到底哪一帧变好了？ | 固定输入、机位和物理预热条件。逐层关闭，核对同帧画面与测量结果，记录急停、回程和持姿时的异常。 | [`replay` · `gallery` · `compare`](docs/live.md#原生回放关层与同帧复测) |

<table>
<tr>
<td width="50%"><a href="docs/live-history.md"><img src="docs/live/yachiyo-sleeve.gif" width="100%" alt="月见八千代 B03 抬起左袖、切换颜文字眼、放下衣袖"></a></td>
<td width="50%"><a href="docs/showcase.md#月航"><img src="docs/live/laffey-stage.gif" width="100%" alt="拉菲Ⅱ 月航 L04 持麦转身，长发、裙摆与两侧舰装跟随"></a></td>
</tr>
<tr>
<td valign="top"><strong>八千代 B03 · 半身表演</strong><br>角色左手在画面右侧。抬袖时看袖口如何承接手势，放下时看腰饰和发丝何时停稳。</td>
<td valign="top"><strong>拉菲Ⅱ L04 · 全身演唱</strong><br>以持麦手和脚底为参照，看重心转移时双马尾、裙摆和舰装的跟随。</td>
</tr>
</table>

三张动图均用项目已完成的非官方同人模型重新编排动作，在 Cubism Web 运行时以 60 Hz 驱动模型物理，采样为 20 fps 静音 GIF。角色经过定制拆件和多轮人工精修。仓库提供工具与示例配置，演示模型及贴图不随仓分发。

## 先试一次

在仓库根目录、[准备好 Python 环境](#准备环境)后，可以先查一次重描问题，再生成制作计划和挂点试算结果。这三条命令使用随仓数据，无需模型、视频或在线服务。

```powershell
python autorig.py live rules 错误重叠
python autorig.py live plan examples/live/plan.json --out build/live/plan
python autorig.py live attach examples/live/attach.json --out build/live/attach
```

打开 `build/live/plan/plan.md` 查看每件材料的动作、遮挡与撤回条件。`build/live/attach/attachment.json` 给出挂点权重和候选顶点。复跑时换用空输出目录。

手头已有 [分层 PSD](docs/live.md#材料与层间审计) 或 [Cubism 运行包](docs/live.md#原生回放关层与同帧复测) 可以直接进入对应阶段。视频求解需要自己的参考片和锚点，原生回放需要模型与 Web 运行库。

## 动态画与角色模型

这里整理了我们做 Live2D 的工作流和可单独使用的 Python 工具。先看成品要让观众看到什么，再决定一张图该怎么拆。

| 你想做的作品 | 拆件从哪里开始 | 交付与验收 |
| --- | --- | --- |
| [**Live2D 动态画**](docs/supervision.md#动态画) · `--route illustration` | 保住原画的构图、视角和姿势。灯穗摆开会露出什么，就先补齐那一小片背景 | 分层 PSD、六秒循环预览，可选原生模型和循环动作。看挂点、露底和首尾衔接 |
| [**Live2D 角色模型**](docs/supervision.md#角色模型) · `--route character` | 从常用机位和动作范围出发，拆开眼口、头颈、发束和衣装，让它们能独立受控 | 可编辑工程与 Cubism 运行包。试眨眼、说话、转头、物理回摆和复位 |

**两条路线都在拆出粗图后再审一次。** 比如肩线上多了一根刺，先把肩膀、头发、肩带逐层放到深浅两种底色上看。残线如果跟着马尾走，就只修马尾。视觉 LLM 对照原画、分件和回拼图标出可疑位置，创作者看过局部修前修后与整张画，再决定用哪一版。[查看粗图监制、局部精修和两条路线的命令](docs/supervision.md)

一张全身立绘里，眼睛往往只占很小一块。我们做 [**8K 分件精绘**](#8k-分件精绘)时，会借拆件的机会给眼睛、发束和领口分别画特写，再按原来的比例拼回全身。

角色一转头，刘海后面的眉尾和眼角也会露出来。哪些细节值得重画，哪些地方需要补全，取决于镜头会推多近、角色要做什么动作。规划拆件、补画与拼装、自动绑定、动作测试，这几个环节都可以单独使用。

## 社区生态与相关项目

Live2D 的拆件、预览、绑定与播放各有擅长的开源工具。这里也推荐相关社区项目，方便按制作阶段选择。

**浏览器快速预览 · [LivLiv Player](https://github.com/livliv-dev/player)**　分层 PSD 可直接在[在线导入页](https://livliv-dev.github.io/player/example/import.html)试看眨眼、口型与转头，无需先安装 Cubism。感谢 LivLiv 社区将 AutoRig 纳入其[兼容生态](https://github.com/livliv-dev/player#plays-well-with)推荐。浏览器预览与本仓库的原生 Cubism 绑定、导出和验收各自独立。

| 方向 | 社区项目 |
| --- | --- |
| 分层与素材准备 | [i-See-through](https://github.com/atemoyacode-sudo/i-See-through)（本地拆件） · [Live2D Parts Splitter](https://github.com/sayaka-aiart/Live2D-Parts-Splitter)（高清分层 PSD） |
| 角色工作流与建模 | [LangCore Live2D Studio](https://github.com/Misakago/langcore-live2d-studio)（分层与网页动作预览） · [live2d-from-image](https://github.com/shino369/live2d-from-image)（自动建模流水线） · [PSD2Live](https://github.com/tsunehimatoi/psd2live)（原生建模与导出） |
| 实现参考与研究 | [NanoLive2D Studio](https://github.com/Return7-T/nano-live2d-studio)（图层后处理） · [NB3 Playground](https://github.com/VITASID57/nanobanana3-live2d-playground)（原色回填） · [Live2D Forge](https://github.com/pengx17/live2d-forge)（缺陷注入测试） |

## 研究成果与案例

<table>
<tr>
<td width="43%" align="center"><a href="docs/showcase.md#月航"><img src="docs/showcase/moon-full.png" width="100%" alt="月航 L04 全身模型，双马尾和袖口自然垂下"></a></td>
<td width="57%" align="center"><a href="docs/showcase.md#白兔迎春"><img src="docs/showcase/spring.jpg" width="100%" alt="白兔迎春 C10，拉菲坐在水榭旁的梅树上"></a><br><a href="docs/showcase.md#悬浮值班"><img src="docs/showcase/orbit-native.png" width="100%" alt="悬浮值班 A06，原生播放器中的展翼动作"></a></td>
</tr>
</table>

上面三件作品都是《碧蓝航线》拉菲与拉菲Ⅱ的非官方同人创作，均经过定制设计与手工精修。点图可进入对应作品页。

- [**月航**](docs/showcase.md#月航)　同一套模型兼顾全身演唱和半身直播。我们分别调整发根和发梢的惯性、举麦与收手的姿势、机械翼的跟随。成品保留了原有横转，俯仰借鉴 THA4。[双轴蒸馏](#用-tha4-学习转头)是后续独立实验。
- [**白兔迎春**](docs/showcase.md#白兔迎春)　从单张坐姿插画出发，补全角色离座后露出的梅树，在网页上实现兔鞋翻转与脚底接地。官模对照只参考公开播放器中看得见的动作。
- [**悬浮值班**](docs/showcase.md#悬浮值班)　原生模型包含 75 段动作和 4 个表情，入场遮罩和展翼都能独立播放。夜港背景、镜头、粒子与实时三维兔鞋由网页绘制。

模型动起来是否自然，可以从几处看出来。转到极限时接缝会不会露出来，轻轻歪头和大幅侧倾之间能否平滑过渡，改完动作再回到正面时，表情有没有走样。

[AutoLoop 实验手记](docs/autoloop.md)记录了我们怎样反复试验。每轮集中改一个问题，用相同的输入和机位重新渲染，结合动态观察与几何、接缝等测量结果决定去留。

## 8K 分件精绘

《月航》的全身定位稿高 1672 像素，从发顶到下巴只有 254 像素。按原比例拼到 4610 × 8192 的画布上，这一段要占约 1244 像素。镜头推到脸前，睫毛的分叉、虹膜里的色阶从哪里来？

**画的时候看神态，拆的时候看动作。** 我们用全身稿定比例，按瞳距和双眼中点把脸部特写对齐。画眼部特写时，可以用整张图的空间去画睫毛和瞳光。到了绑定前，再把眼睑、虹膜和眼白分层，补齐眼球转动时会露出的部分。最后退回半身机位，看看上眼睑是不是抬得太高，把原本的睡眼画成了瞪眼。

**从原始分件直接拼到目标尺寸。** 在[另一组静态试验](docs/detail-assembly.md#一组历史回件的三档复验)里，虹膜原件有 166 × 156 像素，在 8K 画布上只需 144 × 133 像素。若先缩回旧稿的 54 × 50 小框，再放大，刚画好的细节就丢了。

这里的 **8K 指工作画布长边 8192 像素**。导出后还要检查贴图里给眼睛留了多少空间，在实际直播窗口里试眨眼、转头。

[看《月航》的两种机位](docs/detail-assembly.md#月航的两种机位) · [从一只眼试到全身](docs/detail-assembly.md#从一只眼试到全身) · [离线试算分件精度](docs/detail-assembly.md#离线试算和输出裁片)

## 用 THA4 学习转头

**鼻尖往右走了同样的距离，两张脸为什么看起来转得不一样？** 在一组平视对照里，鼻尖都横移了约 71 像素。原版的双眼中点比鼻尖少走了约 27 像素，THA4 蒸馏版只差约 16 像素。眼睛、脸颊、下巴和刘海各自跟着走多少，都会改变转头时的透视感。

我们把 THA4 当作离线动作参考，让角色一边转头一边抬头、低头。Rig Lab 按部件跟踪同一批点，扣除原模型已有的运动，把差值拟合成变形器的水平和纵向增量。这样可以沿用精绘贴图，把眨眼、口型和发梢物理留给原有绑定。

在一次脸部试验中，我们用 25 个姿态拟合，留出 56 个姿态检查。扣除整张脸的平移后，相对参考网格的形状误差从只移植俯仰的 **13.38 像素**降到两轴联合拟合的 **7.42 像素**。这项测量只看几何。神态、眼角遮挡和下巴与颈带的衔接，还要看模型实际动起来的样子。

[双轴蒸馏实验与局限](docs/tha4.md) · [用合成数据离线复算](docs/tha4.md#用自己的数据复算) · [求解器](rig_lab/transfer.py)

## 从哪里入手

手头只有一张原画，可以先走[动态画](docs/supervision.md#动态画)或[角色模型](#从定妆图开始)。拆件前让视觉模型看原画、规划遮挡与活动范围。拆件后再让它看实际回件，找出补画、轮廓与重叠处的问题。

调用在线模型规划或拆件可能产生费用。正式拆件前可以[先核对方案与预计请求数](#先看方案再拆层)。

已有分层 PSD 与图层信息，可以[直接建模](#直接建模)，完整流程见[工作流说明](docs/workflow.md)。

已有导出模型时，可以单独运行 [28 秒四项动作压力测试与双模型对照](docs/research.md)和 [Rig Lab](docs/rig-lab.md) 离线实验。

> 选图、补画、姿态设计与动作验收由创作者把关。本仓库公开源代码、合成示例、制作方法与过程截图，不包含角色模型、原画素材、音频、在线交互播放器，也不包含第三方运行时与模型权重。

[建模过程图解](docs/walkthrough.md) · [随仓 Skill](#使用随仓-skill) · [定妆图拆层](#从定妆图开始) · [准备环境](#准备环境) · [选择输入](#选择输入) · [演示角色](#演示角色的制作过程) · [选择头部动作](#选择头部动作) · [四项压力测试与调参](docs/research.md) · [复现测试](#验证)

![演示角色从关节定位到表情驱动。左图标出耳根、流苏和颈部的旋转中心，中图将三角网格与贴图对齐，右图展示歪头笑眼。](docs/demo-rig.png)

**已有模型可以直接测。** [28 秒回放与同动作对比](docs/research.md)覆盖眨眼、急转、甩发和口播，按帧报告网格翻折、发梢轨迹与指定接缝。新建模型可选九向头部联动和分段重力。提供合成样例，无需角色素材或在线服务。

## 建模工作流

下面以角色模型为例。**每个角色单独规划，图层数量由画面和动作需求决定。** 已有方案、部件或分层 PSD 时可以从对应步骤继续。

**为什么用 ImageGen 2.6 定妆，再用 Nano Banana 3 拆层？**

在本项目的角色立绘制作中，我们认为 **ImageGen 2.6 生成整张立绘的效果优于 Nano Banana 3（NB3）**，所以先用它确定角色外观和画风。选定的定妆图也用于后续的原色回填和合成检查。

**刘海遮住眼角时，怎样判断拆层效果？** 多模态 LLM 根据动作需求规划哪些发束需要独立运动，NB3 按方案拆层并补画遮挡区域。静止时，刘海可能正好盖住了没补全的眼角。

在 PSD 里暂时隐藏刘海，检查眼角的线条是否完整，脸上有没有留下本该随刘海移动的线条和投影。缺笔就补画，残线要清理。绑定后再试着眨眼、转头，观察发束摆开时眼角是否自然。

| 环节 | 参与者与工具 | 具体做法 |
| --- | --- | --- |
| 定妆 | **创作者与 ImageGen 2.6** | 确定角色的脸型、五官、发型和服饰，选定一张正面、中性表情的立绘。 |
| 看图规划 | **通用多模态 LLM** | 结合构图、遮挡和 `--intent` 中的动作目标，决定哪些部分合并、哪些独立运动，逐层给出裁切范围、前后顺序、补画要求和理由。见[规划协议](planner.py)。 |
| 粗拆 | **Nano Banana 3（NB3）或手绘** | [拆层脚本](nb3.py)按计划准备裁切图和提示词。保留每层原始回件。 |
| 监制与精修 | **视觉 LLM、修图者和创作者** | [逐层审图](docs/supervision.md#粗图监制)，标明保留、局部修补或转人工。复看同一区域的修前修后，人工选定后再[组装](planned_layers.py)。 |
| 对齐与原色回填 | **LLM 选择策略，本地执行** | 每层可单独选择保留、纠偏、回填或两者都做。[对齐脚本](layer_fit.py)先处理前景，保护下面被遮挡的补画。 |
| 绑骨与网格 | **通用多模态 LLM 与 PSD2Live** | LLM 在方案中指定父级、网格密度、摆动类型、轴心和角度。[执行器](rig_plan.py)结合透明像素的实际边界计算关节位置，[AutoRig](autorig.py) 调用编辑器应用绑定、网格和物理。 |
| 试模与微调 | **创作者** | 观察微笑时眼睛和嘴角是否协调，转头时头发的回摆是否符合角色设定。根据实际效果修改图层、变形和物理参数，再试同一组动作。 |
| 动作参考（可选） | **视频模型** | 观察参考视频里头肩启动顺序和发梢回摆，将运动要求写入 `--intent`，或据此调整[物理配置](rig.json)。 |

例如，同一条围巾在静态头像里可以和衣服合层。需要随转身飘动时，可以把末端单独拆出，补画后方的衣料，将末端挂到身体，并把旋转中心设在围巾结附近。没有围巾的角色无需生成这些部件。

定妆图和可选的视频参考由使用者准备。脚本不直接调用定妆或视频模型。

## 演示角色的制作过程

[过程图解](docs/walkthrough.md)记录了演示角色从[遮挡补画](docs/walkthrough.md#遮挡补画)、[图层组装](docs/walkthrough.md#图层总览)到[口型与表情](docs/walkthrough.md#口型与表情)的制作过程。新角色会单独规划。

演示角色采用了 Nano Banana 3 拆出的 **11 张透明部件图**，其中 6 张覆盖全画布，另外 5 张保留眼口细节。组装脚本把左右眼、刘海和配饰进一步拆开，得到 **38 层**的 1280 × 1280 PSD。搭配九向参考图和[当时的角色配置](examples/demo/rig.json)导出后，Cubism Web 读取到 **40 个可绘制部件和 53 个参数**。

<details>
<summary>展开查看演示角色的 38 层拆分总览</summary>

前两格是参考图和静止合成，最后一行是分开的流苏和发夹。图中 7.12 只统计前景，和下文全图误差的[统计范围](docs/walkthrough.md#静止合成)不同。

![演示角色的两张对照缩略图及 38 个图层。](docs/process/layers.jpg)

</details>

**为什么要把发夹和流苏拆开？** 转头时，发夹跟着头部走，流苏还要绕悬挂点独立摆动。因此[组装脚本](examples/demo/assemble_rgba.py#L224)把它们分成两层，再分别绑定。

1. **[定位关节](autorig.py#L43)**　脚本从图层边界算出 21 个旋转中心。流苏的旋转中心位于图层横向中点、距顶部 6% 的位置。这样流苏摆动时，上端仍靠近发饰。
2. **[绑定网格](autorig.py#L516)**　脚本把流苏、发饰和发束绑定到头部，让它们随头转动。中图左半显示实际三角网格，右半显示同一姿态的纹理。导出时嘴部多了上、下唇两条描边，所以可绘制部件比 PSD 图层多两个。
3. **[驱动笑眼](autorig.py#L755)**　右图把双眼开度设为 0、笑眼参数设为 1。模型隐藏眼白、虹膜和普通睫毛，显示两条弧形笑眼线，同时将嘴部开度设为 0.48。

**同样歪头，为什么后一排的长发更接近竖直？** 对比两排最左和最右的发尾。上排是早期版本，下排在发根加入反向旋转，抵消一部分头部和身体的倾斜。金色发夹仍然随头转动，下方流苏则自然垂落。

![早期歪头测试，长发随头部向两侧斜出。](docs/process/tilt-before.jpg)

![加入重力补偿后，同样五组倾斜参数下的发尾与流苏更接近竖直。](docs/process/tilt-after.jpg)

仓库仅提供演示角色的静态教学图，未附原画、分层 PSD、模型工程或运行包。

## 使用随仓 Skill

仓库自带 [`nb3-cubism-pipeline`](.agents/skills/nb3-cubism-pipeline/SKILL.md)，包含 [NB3 透明拆层与坐标规范](.agents/skills/nb3-cubism-pipeline/references/nb3-native-rgba-protocol.md)和[绑定、物理与验收要点](.agents/skills/nb3-cubism-pipeline/references/cubism-rig-laws.md)。保留整个项目目录，按[准备环境](#准备环境)安装依赖后，在仓库根目录让支持 Skill 的助手执行以下示例任务。

> 用 $nb3-cubism-pipeline 查看 inputs/neutral.png，按眨眼、说话和转头的需求规划拆层。先给出每层的拆分理由、遮挡补画和运动方式，生成本地方案与裁切预览，先不调用在线服务。

如果助手没有自动识别技能，直接让它读取 `.agents/skills/nb3-cubism-pipeline/SKILL.md`。已有 PSD 和同名 `.psd.json` 时，可以从质检与绑定开始。

## 选择输入

| 已有素材 | 起点 | 需要准备的内容 |
| --- | --- | --- |
| 一张正面定妆图 | [拆层并建模](#从定妆图开始) | 竖图或方图等原始立绘、动作需求和视觉 LLM 或现成方案 |
| Nano Banana 3 部件图 | [按方案组装](#按方案组装) | 定妆图、规划文件与透明 PNG。旧素材可用[演示预设](#部件组装) |
| 分层 PSD | [直接建模](#直接建模) | 同名的 `.psd.json` 图层信息文件 |

方形画布可以额外提供同一角色的 3×3 九向参考图，用于[转头拟合](#转头拟合)。视频仅供观察动作节奏。浏览器预览另需兼容的 Web 运行库。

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

将定妆图放在 `inputs/neutral.png`。把动作和细节要求写进 `--intent`，比如只做眨眼和说话，或需要大角度转头、单侧长辫分段摆动。省略时按表情、说话和头部动作规划。

### 连接模型

四种联网操作都需要显式开启。`--llm` 发整图和需求给视觉模型做规划，`--supervise` 发逐层对照图和审图要求给同一模型。`--nb3` 向拆层服务发送缺件的裁片和提示词，`--refine` 向它发送待修层的整张粗图与修补指令。大裁片和对照图可能包含全图。两项服务都可能计费，请确认素材可外发，也可[全程离线](docs/supervision.md#离线使用)。

两个基址都应包含接口版本路径，如 `/v1`。脚本会追加 `/chat/completions`，使用 Bearer 密钥和内嵌 PNG。视觉模型须能读图并返回 JSON 文本。拆层接口须支持 `Nano-Banana-3`，在 `choices[0].message.content` 或 `message.images` 返回单张透明 PNG 的 `data:image/png;base64,...`。仅返回下载链接的服务需自行适配。

```powershell
$env:PLANNER_BASE_URL = Read-Host "视觉 LLM 的 HTTPS 基址"
$env:PLANNER_MODEL = Read-Host "支持图片输入的模型 ID"
$env:PLANNER_API_KEY = [System.Net.NetworkCredential]::new("", (Read-Host "视觉模型密钥" -AsSecureString)).Password
$env:NB3_BASE_URL = Read-Host "NB3 的 HTTPS 基址"
$env:NB3_API_KEY = [System.Net.NetworkCredential]::new("", (Read-Host "NB3 密钥" -AsSecureString)).Password
```

### 先看方案再拆层

```powershell
$goal = "直播半身，眨眼、说话、转头。长辫需要分段回摆，头饰固定。"
$job = @("--image", "inputs/neutral.png", "--route", "character", "--intent", $goal, "--out", "build/portrait")
& $py -X utf8 autorig.py @job --llm --stop-after plan
```

查看 `build/portrait/nb3/plan.json`。`rationale` 解释整体取舍，`layers` 从后向前排列，`reason` 说明每层存在的理由。结合 `crops/` 与 `requests.json` 检查裁切边缘、被挡住的内容和预计请求数。以下仅示意一层的写法。

```json
{
  "name": "braid_left",
  "box": [120, 240, 350, 935],
  "prompt": "单独保留左侧长辫，补齐被肩部遮住的发束，去除肩膀和背景。",
  "parent": "head",
  "mesh": "dense",
  "finish": "align_restore",
  "physics": "strand",
  "pivot": [0.48, 0.05],
  "tip": [0.43, 0.97],
  "max_deg": 7,
  "reason": "发根随头转，辫梢需要延迟回摆。"
}
```

- `box` 是全图千分比坐标，依次为左、上、右、下。`pivot` 是部件实际像素边界内的相对坐标，左上角为零点。
- `parent` 可选 `head`、`body` 或沿用编辑器语义绑定的 `auto`。`mesh` 可选 `auto` 或局部加密 `dense`。
- `physics` 可选 `auto`、固定 `fixed`、单段摆动 `swing` 或两段弯曲 `strand`。后两者要提供 `pivot` 和 `max_deg`。眼口等标准部位使用[语义名称](#图层要求)才能启用对应表情逻辑。自定义配饰可独立命名并指定父级。
- 对 `strand`，规划器可在与 `pivot` 相同的坐标系标出自由端 `tip`。弯曲方向由两点决定。旧计划没有 `tip` 时，沿部件长边选离根部较远的一端。弯曲或分叉的造型应显式标点，必要时拆成多层。可在 `summary.json → diagnostics.planned_physics` 核对实际采用的端点和来源。
- 明确挂到头部的独立部件可以指定 `cylindrical_turn`。在 `cylindrical-x` 模式中，`project` 让它参与前表面的圆柱投影，`inherit` 仅跟随父级。省略时沿用对应语义部件的默认处理。
- `finish` 由 LLM 根据每层的可见内容选择，含义见[修正拆层结果](#修正拆层结果)。省略该字段的旧方案保持原样。

每个缺失图层对应一次 NB3 请求。`--max-requests` 只限制本次运行的 NB3 请求数，默认上限为 48。例如，还缺 12 层时设为 `--max-requests 5`，脚本会保留方案，在发出第一条 NB3 请求前停止。视觉模型规划和外部助手的用量需另行核对。

确认方案和用量后，在同一个 PowerShell 窗口继续。第一步补齐粗件并生成本地对照图。第二步让视觉 LLM 逐层审图。示例最多审 12 层，超过上限会暂停，请根据实际预算决定。

```powershell
& $py -X utf8 autorig.py @job --nb3 --stop-after review
& $py -X utf8 autorig.py @job --supervise --max-reviews 12 --stop-after review
```

打开 `build/portrait/nb3/review/decisions.json`。有待修或拿不准的层，先按[精修步骤](docs/supervision.md#局部精修)处理。检查 `after.png` 和修前修后局部图，认可后再组装。

```powershell
& $py -X utf8 autorig.py @job --accept-review --ref inputs/neutral.png --stop-after psd
Remove-Item Env:PLANNER_API_KEY, Env:NB3_API_KEY -ErrorAction SilentlyContinue
```

中断后先核对服务端计费，再用相同图片、动作需求和输出目录重跑。脚本复用已有方案和通过格式检查的部件，不自动重试。换图、改需求或修改方案时使用新的输出目录。

对照原画检查 `build/portrait/layers/rest.png`，再打开同目录的 `portrait.psd`，逐层查看眼口、发丝和阴影。确认分层后，保留旁边的 `portrait.psd.json`，用以下命令绑定并导出。

```powershell
& $py -X utf8 autorig.py --psd build/portrait/layers/portrait.psd --out build/portrait-rig
```

旧命令省略 `--route` 时仍走原有的角色流程，会跳过新增的粗图监制。新项目建议明确指定路线，沿用同一份 `--intent` 和输出目录。

### 修正拆层结果

对照下面两张图右侧的热力图。上图保留拆层原色，下图回填可见区域的原色。发顶和衣料上的大片色差减少，发梢轮廓仍需检查。演示角色的全图 RGB 平均绝对误差从 3.720 降到 2.871，详见[静止合成对照](docs/walkthrough.md#静止合成)。

![回填前的参考图、合成图与五倍差异热力图。](docs/process/rest-before.jpg)

![原色回填后，热力图中的发顶和衣料内部变暗。](docs/process/rest-after.jpg)

| `finish` | 适用情况 | 本地处理 |
| --- | --- | --- |
| `keep` | 表情差分、透明材质、刻意重画或不确定的部位 | 保留部件原样 |
| `align` | 有纹理的部件发生轻微平移 | 在裁切范围内尝试整像素平移，不缩放或扭曲 |
| `restore` | 位置已对齐，局部颜色或笔触有变化 | 从定妆图回填可见区域的 RGB，保持 Alpha |
| `align_restore` | 位置和笔触都需要校正 | 先匹配位置，再检查哪些像素可以回填 |

对齐的搜索半径随画布尺寸变化，范围为 2 至 8 像素。纹理不足、候选位置难以区分、改善太小或遮挡过多时保留原位。回填只处理不透明、未被上层遮盖、与原图近色的 3×3 邻域中心。已识别的替换笑眼和备用张嘴层不参与静止姿态修正。可在 `layers/layer_fit.json` 查看 `shift`、`status` 和 `restored_pixels`。原始 `nb3/parts/` 不会被改写。

**用旧部件试新方案**　复制 `build/portrait/nb3/plan.json` 为 `inputs/revised.json`，修改需要的 `finish` 或绑定参数，使用新的输出目录。

```powershell
& $py -X utf8 autorig.py --route character --image inputs/neutral.png --plan inputs/revised.json --reuse-parts build/portrait/nb3 --stop-after review --out build/revised
```

脚本核对路线、原画像素和画布尺寸，按图层名复用裁切、补边与拆层提示词完全一致的粗件。调整顺序、绑定或 `finish` 可以复用。新部件、改过裁切或拆层提示词的部件需要补齐。上面的命令离线执行，只有显式加上 `--nb3` 才会请求缺件。请在新目录重新审图。

### 按方案组装

没有视觉模型 API 时，可以把规划交给能看图的外部助手。以下第一条命令只在本地生成 `nb3/portrait.png` 和 `nb3/instructions.txt`。将这两个文件交给助手，把它返回的完整 JSON 保存到 `inputs/plan.json`，再执行第二条命令。

```powershell
$job = @("--image", "inputs/neutral.png", "--route", "character", "--out", "build/manual")
& $py -X utf8 autorig.py @job --stop-after plan
& $py -X utf8 autorig.py @job --plan inputs/plan.json --stop-after plan
```

按 `nb3/requests.json` 的 `output` 文件名将对应透明 PNG 放到 `build/manual/nb3/parts/`。也可在下一条命令中加 `--nb3` 在线补齐。没有方案时脚本会提示先规划，不会改用演示角色的图层清单。

```powershell
& $py -X utf8 autorig.py @job --stop-after review
# 先按监制说明填写 decisions.json，提供修件后重跑上一条，核对 after.png。
& $py -X utf8 autorig.py @job --accept-review --stop-after psd
& $py -X utf8 autorig.py --psd build/manual/layers/portrait.psd --out build/rig
```

检查 `layers/rest.png`、`layers/portrait.psd` 和 `layers/portrait.psd.json`。信息文件的 `rig_plan` 保存逐层绑定方案，从 PSD 继续时仍会执行。完整导出后，`summary.json` 的 `diagnostics` 记录实际挂接、局部加密和物理设置。

组装透明部件时，PSD 图层只应用一次 Alpha。若旧工程中的发丝或薄纱比 `layers/rest.png` 更淡，可复用原始透明分件在新目录重新组装。已有的手绘蒙版请保留。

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

输入 `avatar.psd` 旁边应有 `avatar.psd.json`。按方案组装和演示预设都会生成这对文件。手工准备时，按画布坐标记录每个图层的外接矩形和深度。以下片段只示范一个部件。

```json
{
  "frame_size": [1280, 1280],
  "parts": {
    "face": {"tag": "face", "xyxy": [420, 300, 860, 880], "depth_median": 0.55}
  }
}
```

使用顶层像素图层并保持图层名称唯一。质检要求至少有一个图层，每层都要有名称和可见像素，信息文件覆盖全部图层且画布尺寸一致。缺少 `rig_plan` 时沿用按名称识别部位的默认绑定。常用名称如下。

| 部位 | 图层名称 |
| --- | --- |
| 身体 | `face`、`neck`、`neckwear`、`topwear`、`jacket_l`、`jacket_r`、`tie` |
| 眼口 | `eyewhite-l`、`irides-l`、`eyelash-l`、`eyebrow-l` 及对应 `-r`，另有 `nose`、`mouth`、`lip_closed` |
| 头发 | `front hair`、`back hair`、`bang_l`、`bang_c`、`bang_r`、`side_hair_l`、`side_hair_r`、`ahoge` |

单独执行图层检查时可指定与 PSD 同构图的中性参考图。提供 `--ref` 后默认要求 RGB 平均绝对误差不超过 8，省略时只做结构检查。检查结果不代替转头时的遮挡和变形检查。

全图平均值可能掩盖小部件的错位。提供 `--ref` 后，`QA_gate_report.json` 中的 `diff_metrics.visible_regions` 按局部平均误差从高到低列出可见区域。每个像素归到最上方 Alpha 大于 24 的静止图层，未覆盖区域单列。该排行提示从哪里看起，邻近图层错位也会影响这个数值。它不改变全图通过条件。

```powershell
& $py -X utf8 qa.py --psd inputs/avatar.psd --ref inputs/neutral.png --out build/check
```

## 部件组装

以下两套独立预设用于复现早期演示，不参与 LLM 规划。新角色请先看[从定妆图开始](#从定妆图开始)。两套脚本都从已有部件图生成 `portrait.psd` 和 `portrait.psd.json`。它们使用固定的 1280×1280 半身构图，换角色时先校正眼口区域、刘海分区和服饰位置。单独运行组装脚本无需密钥。

- [透明部件预设](examples/demo/assemble_rgba.py) 读取 11 张 RGBA 图。全画布文件为 `nb3_01_back_hair.png`、`nb3_02_topwear_body.png`、`nb3_03_neck_shoulders.png`、`nb3_05_face_clean.png`、`nb3_06_front_hair.png`、`nb3_07_ears_pins_tie.png`。五张局部图为 `nb3_08_eyewhite_v2.png`、`nb3_09_irides.png`、`nb3_10_eyelashes.png`、`nb3_11_eyebrows.png`、`nb3_12_mouth_open.png`。裁切区见 `EYE_RECT` 和 `MOUTH_RECT`。
- [底色部件预设](examples/demo/assemble_keyed.py) 用已有模板 PSD 保留服饰、配饰和部分五官。绿底图为 `front_hair.jpg`、`back_hair.jpg` 和 `eyewhite.jpg`。白底图为 `face.jpg`、`neck.jpg`、`irides.jpg`、`eyelashes.jpg`、`eyebrows.jpg` 和 `mouth_open.jpg`。底模所需图层见脚本中的 `required`。

[准备环境](#准备环境)后，按素材选择一组命令。

```powershell
# 透明 PNG（演示角色使用这条路径）
& $py -X utf8 examples/demo/assemble_rgba.py --ref inputs/neutral.png --layers inputs/rgba --out build/rgba
& $py -X utf8 autorig.py --psd build/rgba/portrait.psd --overrides examples/demo/rig.json --out build/rig-rgba
```

```powershell
# 带底色的 JPG 和模板 PSD
& $py -X utf8 examples/demo/assemble_keyed.py --base inputs/template.psd --ref inputs/neutral.png --layers inputs/keyed --out build/keyed
& $py -X utf8 autorig.py --psd build/keyed/portrait.psd --overrides examples/demo/rig.json --out build/rig-keyed
```

## 选择头部动作

同一份 PSD 可以分别导出几种动作，比较时给每次构建指定不同目录。没有九宫格也能做转头。让规划助手根据角色的可动部位、遮挡关系和动作需求选择方案。

| 想检查的效果 | 导出选项 | 观察重点 |
| --- | --- | --- |
| 正面说话、眨眼和歪头 | `--head-mode planar` | 锁定头部 X、Y，保留视线、口型、表情、Z 轴倾斜和摆动 |
| 单独左右转头 | `--head-mode cylindrical-x` | [圆柱投影](cylindrical_x_rig.py)让远近眼宽度随转向变化，检查刘海接缝和眼尾 |
| 左右转头，也要抬头、低头 | `--head-mode parallax` | [分层视差](head_motion.py)根据脸部尺寸分配五官、前后发和饰物的位移，检查下巴与颈部衔接 |
| 联合处理左右转头、俯仰和发根 | `--head-mode spherical-xy` | [九向联合绑定](docs/research.md)同时控制脸缘、五官和发片，适合分层半身像 |
| 已有配准良好的九宫格 | `--flow build/flow/flow.json` | 按[参考图拟合](#转头拟合)，核对肩线和极位 |
| 沿用编辑器基础绑定 | 省略上述两个选项 | 使用随仓默认配置时保留基础头部动作 |

圆柱、视差和九向联合绑定需要名为 `face` 的图层。以下四条命令各自独立，按需选用。使用 `--image` 从定妆图完整导出时也可以加同样的选项。`--head-mode` 与 `--flow` 互斥。

```powershell
& $py -X utf8 autorig.py --psd inputs/avatar.psd --head-mode planar --out build/planar
& $py -X utf8 autorig.py --psd inputs/avatar.psd --head-mode cylindrical-x --out build/cylinder
& $py -X utf8 autorig.py --psd inputs/avatar.psd --head-mode parallax --out build/parallax
& $py -X utf8 autorig.py --psd inputs/avatar.psd --head-mode spherical-xy --out build/xy
```

在 `summary.json` 查看 `diagnostics.head_mode` 和实际生成的模块。[查看演示角色的三组实测图](docs/walkthrough.md#同一份-psd-的三种检查)。圆柱模式的 X 输入为 ±30 时，默认投影角为 ±13.8°，近侧的横向放大系数为 1.022，颈部最多跟随旋转 0.65°。视差模式的扩展侧转用 `ParamAngleX2` 继续平移，图上的 ±60 表示两段控制量之和。

[rig.json](rig.json) 默认把眉毛绘制到刘海前方，不透明度为 0.72。想保留导入时的不透明度，可将 `translucent_brows_over_bangs` 设为 `false`。笑眼月牙、鼓腮生气、委屈低眉三个附加表情按可用参数写入 `Add` 增量。宿主里的表情切换和面捕叠加需要单独试用。

VTube Studio 的 `BrowLeftY` 和 `BrowRightY` 分别驱动 `ParamBrowLY` 和 `ParamBrowRY`，控制整条眉毛升降。缺少对应眉毛图层或高度参数时，导出会跳过该侧映射。启用 `enable_vbridger` 时，生成器在眉毛当前父级的局部坐标中拟合变形器，表情通过 `ParamBrowLForm` 和 `ParamBrowRForm` 单独控制倾斜。`vbridger.brow_form_tilt` 调整倾斜幅度，默认值为 0.12。

## 转头拟合

拼图从左到右对应 X 轴 −30、0、+30，从上到下对应 Y 轴 +30、0、−30。中间一格为正面。每格保持相同取景，`--size` 等于方形 PSD 的边长。脚本以躯干配准九个姿态，构造 8×8 网格，并检查三角形翻折。

```powershell
& $py -X utf8 fit_grid.py --grid inputs/poses.png --size 1280 --out build/flow
& $py -X utf8 autorig.py --psd inputs/avatar.psd --flow build/flow/flow.json --out build/turn
```

复制 [rig.json](rig.json) 并用 `--overrides` 传入修改版，可以调整头转幅度、肩颈联动、各发束摆动和附加表情。`physics_profiles.swing` 和 `physics_profiles.strand` 分别设置单段和双段摆动。明确指定的自定义部件按运动类型取值，使用计划中的支点和角度。没有计划或使用 `auto` 时，标准部件保留语义回退。旧的逐部件 `physics` 配置仍可用于这些回退；[演示目录](examples/demo/)保留了原配置和两套固定裁切脚本。对称拟合会削弱不对称发型的差异，需查看极位和回正效果。

显式规划的物理参数 ID 默认取决于图层名，新增图层或重排不会改变已有 ID。更名后请核对宿主映射。若已有宿主绑定依赖旧的 `ParamPlannedN`，在覆盖配置加入 `"planned_parameter_ids": "legacy-order"` 并维持原计划顺序。

## 转头与发梢回摆

![演示角色在横向转头参数为负三十、零和正三十时的头部控制网格。下图记录转头后 1.5 秒内发根和发梢的参数变化。](docs/demo-response.png)

固定 `ParamAngleY = 0`，只把 `ParamAngleX` 依次设为 −30、0、+30。对照上排三张图，能看到眉心上方的控制点随额头左右移动。这里叠加的是头部变形器的控制网格，首图的三角形则属于各个可绘制部件。

[光流拟合](fit_grid.py#L120)先对齐躯干，再估计每个姿态相对正面的位移。脚本将位移采样到 9 × 9 个控制点上，组成 8 × 8 个格子。[写入关键形](autorig.py#L150)时，脚本把位移乘以[默认倍率 0.92](rig.json#L19)。演示角色的九个姿态都通过了[网格翻折检查](fit_grid.py#L32)。

**为什么发梢还在摆动？** [两段式物理绑定](autorig.py#L1669)用第一段控制发根旋转，第二段控制发梢弯曲，两者可以在不同时间回正。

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

眉毛回归会核对无眉图层时的映射、抬眉输入和生气、委屈表情的参数，并重开九向联合模式的合成工程，检查两侧眉毛的局部范围、升降与眉形的独立关键形，以及眉头和眉尾的运动方向。

测试用合成图和本机模拟接口分别返回 6 层横图机械角色、8 层竖图以及 45 层方图。机械角色没有发束和丝带图层，并显式清空旧版逐部件配置。测试重开保存的工程，检查横向翼片的圆柱转头位于摆动关节之上、发梢贴合网格，并检查向上冠饰与躯干吊坠的物理输出。方图故意把辫子向右移动 3 像素、向上移动 2 像素，并给围巾上的 117 个像素加上色差。测试要求修正后的静止图与原图 RGBA 逐像素一致，再用真实 PSD2Live 检查工程、MOC3、九向拟合、局部网格、物理输出和运行包校验值。复用导出的 PSD 继续检查平面、视差、圆柱和九向联合模式，覆盖不同父级的发夹与流苏、附加表情和 VTube Studio 参数映射。测试不调用收费模型，不使用演示角色原画。真实 LLM 的拆分判断和 NB3 的补画质量需要用目标角色另行验收。默认会清理临时产物。要保留机械角色并测量导出后的真实顶点，可在新目录运行以下命令。第二条沿用预览所需的 Playwright、Chromium 和本地 Cubism Web 库，`--vendor` 指向三个 JS 文件所在目录。脚本分别在头转 −30、0、+30 时将关节或末端扫到两个极值，记录离标注根部和末端最近的各 10% 顶点的位移中位数、翻面和回中误差。`0.35` 是这个合成样例的根部／末端位移比上限，可省略或按其他角色调整。

```powershell
& $py -X utf8 tools/reproduce.py --mascot-out build/mechanical
& $py -X utf8 tools/measure_strands.py --export build/mechanical/export --vendor vendor --output build/mechanical/motion.json --max-root-ratio 0.35
```

实现参考了 [NanoLive2D Studio 的图层后处理](https://github.com/Return7-T/nano-live2d-studio/blob/main/src/engine/partPostProcessor.ts)、[NB3 Playground 的原图色彩回填经验](https://github.com/VITASID57/nanobanana3-live2d-playground) 和 [Live2D Forge 的缺陷注入测试](https://github.com/pengx17/live2d-forge)。这里用 Python 独立实现，沿用现有依赖。

可选的 [preview.py](preview.py) 使用 Playwright 加载导出的模型，在本地生成姿态对照图。将自行取得的兼容 Web 运行库 `live2dcubismcore.min.js`、`pixi.min.js`、`cubism4.colors.min.js` 放在 `vendor/`。已有 Chromium 可用 `--chrome` 指定路径。

```powershell
& $py -m pip install playwright
& $py -m playwright install chromium
& $py -X utf8 preview.py --build build/avatar --vendor vendor
```

已用 36 层和 38 层 PSD 验证编辑器导出和 Cubism Web 加载。VTube Studio 的实机跟踪和其他角色的画面效果需要另行确认。

若只做到分层 PSD 阶段，也可先用 [LivLiv Player 在线导入页](https://livliv-dev.github.io/player/example/import.html) 浏览器预览，见[社区生态与相关项目](#社区生态与相关项目)。

## 许可

本仓库的原创代码和配套文档采用 [MIT 许可证](LICENSE)。作品截图、角色设定、原画、模型和音频不在 MIT 授权范围内。PSD2Live、Live2D Cubism 和其他第三方工具及运行库遵循各自许可。
