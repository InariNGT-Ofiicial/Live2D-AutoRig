# AutoRig v2 · 直播模型制作与复测

[制作决策回顾](live-history.md) · [手工审美判断库](decisions.md) · [工程案例](../examples/live/cases.json) · [示例目录](../examples/live/) · [原有工作流](workflow.md)

先把模型的用途写清。直播半身优先保证近景轮廓、眼口、发根和袖口，脚底用于检验站姿。新角色要先对独立原画和用途作出人工决定，再开始拆层。已有模型可以直接从回放进入。每一步都用新目录，保留上一版。

在仓库根目录使用 Python 3.12，先按[安装说明](commands.md#准备环境)安装 requirements.txt。回放另需 Playwright、Chromium 及自行提供的 Cubism Web 运行库。运行 `python autorig.py live --help` 或 `python -m live_workflow --help` 查看命令。命令只读本地素材，不代发生成请求。

## 从问题找到试验

```powershell
python autorig.py live rules 错误重叠
python autorig.py live rules 远眼 --limit 4
python autorig.py live rules --verdict 反例 --json
python autorig.py live rules 57
python autorig.py live plan examples/live/plan.json --out build/live/plan
```

1–57 来自[教程试模](../examples/live/decisions.json)，含原片定位、独立试验、反查项和保留原版的情况。101–114 是本项目的制作判断，包括走过的弯路。搜索支持编号、关键词和试件图层名。先按症状找候选，再读反例。案例的旧参数只对原角色、机位和输入成立。

`plan` 逐件规定运动、根部、移开后露什么、何时撤回，以及要查的题号。可选 `--layers manifest.json` 交叉检查所有名字并列出缺少锚点的材料。`binding` 选 video、standard 或 existing，分别代表参考动作路线、常规绑定、已有模型复测。它输出制作计划和复查表，不会代为选稿或开跑收费服务。

## 材料与层间审计

**先决定什么必须重叠。** 主鬓需要压住发根，耳朵在鬓发后必须画全，流苏移开后腰封必须连续。只有一层负责同一段外轮廓。底图被盖住的部分可以有材质和体积，但不能再留一个会独立移动的旧发尖、线稿或挂件。

```powershell
python autorig.py live inventory --psd inputs/head.psd --out build/live/draft
# 在副本中填写清单，每件的边界和锚点来自原画与预期动作
python autorig.py live audit inputs/manifest.json --parts inputs/tiles --viewer --out build/live/returns
python autorig.py live audit inputs/manifest.json --psd inputs/head.psd --viewer --out build/live/assembled
```

清单模板故意留空。未填完时也可以运行审计看候选区，但不会通过。按[双层示例](../examples/live/manifest.json)填写。文件名、示例尺寸和阈值均需按自己的素材替换。

| 字段 | 用法 |
|---|---|
| canvas、rect | 原画宽高。每个 PNG 取去除补边后的原生像素，裁片位置为画布像素 [左,上,右,下)，裁片尺寸必须匹配。独立目录默认 名称.png，可用 file 改名。PSD 取实际边界 |
| name、kind | 全部独立层含隐藏层逐件登记。strand 为有根尖的连续束，sheet 为一般整片，insert 为需要补底的小件，islands 为有意分离的岛。缺件、多件、重名均拦截 |
| integrity | anchors 用整张画布 0–1000 坐标，至少两个不同的真实着色点。发束强制 root、behind、tip，位置应在原计划的材料内部。除 islands 外 connected 为 true。tolerance 也是千分坐标。allow_edges 只写确需越界或裁切的方向 |
| edge、owns | silhouette 和 mixed 列出唯一轮廓段名称，如 hair_left_outer。internal 写 ink_basis 说明如何确认内部接缝没有描边。detail 用于内部细节。自动查重依赖一致的段名 |
| links | attach 验证根与父层挂点，backing 验证独立件下的补底，后者需写 reveal_basis 说明独立看底图的依据。两端锚点都要有材料，max_px 按画布像素。发束要有根部连接，insert 要有补底 |
| moves_against | 列出会相对位移且需查交界的伙伴。每一对都要在 pairs 指定 reveal、separate 或 alternate。只说“当前有覆盖”不能让相对运动通过 |

### 逐对判断

所有原生裁片按实际坐标两两求交。报告的 contacts 包含实际相交或已声明的组合。相同位置、相同尺寸、完全相同像素会拦截，确为互斥替代时登记 alternate 并复核。局部检测统计 alpha ≥160、5×5 邻域明度差至少 20、同位置 RGB 每通道按 8 级步长量化后相同的细节。最大八连通区达到 12 px 时标记 coincident_detail。它会漏掉错开、重描改色的线，也会把有意复用的材质列为候选。框标的是最长连通区或交叠区域，面积不会直接变成审美得分。

| relation | 要回答的问题 | 检查 |
|---|---|---|
| scan | 未指定策略时有哪些可疑重描 | 全部层对自动查，必要时在 pairs 中用同顺序登记复核 |
| separate | 两块材料是否应当分离 | 任一 alpha 均大于 24 的共同位置都会拦截 |
| cover | 固定搭接量是否够、是否过宽 | 必须相交。可加 area_px 两端含界的像素范围，或 require_psd_order 检查 PSD 内 top 高于 base |
| reveal | 上层移动以后，底图能否独立接住 | region 是上层内的原生像素矩形。offsets 填最不利相对位移，如 [-15,0]、[15,0]。原来实心、移开后透明的位置要求底图实心。探针没有揭开任何像素也不通过 |
| alternate | 是否真是手势、表情等替代件 | 记录复核依据，再用回放 layer_pairs 的 exclusive 检查是否同时启用 |

`--viewer` 在输出目录写出 overlap.html 和只供本地查看的分层 PNG。拖动、换位、看底图，再查 semantic-audit.json 的 errors 与 review。PSD 组蒙版、混合效果及真实曲面变形不能仅凭两张裁片判断。层序依赖 PSD 记录顺序，导出后重新检查运行时顺序。

硬错误退回拆件或改正错误声明。软提示人工核对后，在对应 layer 的 review 写入本次报告的 evidence、逐项一致的 items 和具体 basis。层对在对应 pair 的 review 写 evidence 和 basis。图片、位置、层序或相关规则变化需重新核对。切勿自动填“通过”。证据摘要用于识别过期记录，不证明执行过人工验收。

**实际接入**　独立回拼先对照原画看神态、脸型、轮廓和材质。需要常规绑定时使用以下入口，它强制传入清单，审计失败在进入绑定器之前停止。

```powershell
python autorig.py live bind inputs/manifest.json --psd inputs/head.psd --ref inputs/neutral.png --out build/live/rig
python autorig.py live audit inputs/manifest.json --psd inputs/head.psd --cdi inputs/head.cdi3.json --out build/live/export
```

绑定沿用已有 PSD2Live 环境、侧车和角色配置要求。旧入口保留兼容行为，用 `--semantic-manifest inputs/manifest.json` 启用同一检查。外部绑定路线或视频实验直接先跑 audit，返回码非零时不要进入下一步。CDI 比对用于同一批一一对应的层名，拆合或添加绘制件后要更新清单。名称吻合不能证明 UV、次序和外观正确。

## 让根部跟随真实挂点

```powershell
python autorig.py live attach examples/live/attach.json --out build/live/attach
```

父网格内定位 anchor，子网格内定位 root，分别在静止态求三角形与重心权重。把父挂点相对静止态的位移减去子根已有位移，再按 weights 从根传向梢。axis 可只取 x 或 y，用于保留原来的纵向形变。计算每段线性插值内三角形面积比的最小值，端点都正确也可能在中间翻面。attachment.json 给出候选顶点，未直接写入模型。接入方检查 passed 再采纳，非线性曲线仍需重放。

## 参考动作求解

```powershell
python autorig.py live solve inputs/anchors.json --video inputs/guide.mp4 --out build/live/take
```

复制[标注结构](../examples/live/anchors.json)，把示意数字全部换为本片测量。帧号从零开始，标首尾、转折、停顿和斜向。各帧的 points 是同一顺序的原视频像素点，stabilizers 用从零开始的索引指向衣领等稳定参照，values 为本模型的人工标定输入，ranges 用本角色允许范围。多个镜头应分段。关键点消失时换可靠点或重新分段。

在每对相邻锚点之间做双向跟踪。两个方向的结果相差越大，跟踪权重越小。丢点时，按两个锚点之间的实际经过时间做线性插值。例如两端相隔 100 毫秒，位于第 20 毫秒的丢点按 20% 补位。双向融合和补点都使用视频时间戳。若时间戳缺失、重复或倒退，整段视频统一按标称帧率计时。

用稳定点中位移消除共同平移，按标注解正则化映射，形状保持插值校正锚点残差。报告记录原始点、分歧、丢点、拟合前后范围与时间映射。检查 review_by_point、review_frames、clipped_frames 和 anchor_only。低分歧仍可能跟错同一特征。它求解已标定通道的输入，不能凭视频直接重建分层、网格、物理或任意模型。

输出 reference.json 与 60 Hz 的 solved.motion3.json。先观察未经限幅的 raw_inputs，再决定回头修标定还是限制目标幅度。真实物理输出保持由模型计算，影片专用补键不能写成直播能力。

## 原生回放、关层与同帧复测

```powershell
python -m pip install playwright
python -m playwright install chromium
python autorig.py live replay --spec inputs/watch.json --model inputs/rig/head.model3.json --vendor vendor --take build/live/take/reference.json --frames 0 75 210 --hide sweep_r frame_r --out build/live/base --strict
python autorig.py live gallery --video inputs/guide.mp4 --take build/live/take/reference.json --replay build/live/base --out build/live/pairs
python autorig.py live compare build/live/base/report.json build/live/variant/report.json --out build/live/diff
```

- vendor 自备 live2dcubismcore.min.js、pixi.min.js、cubism4.colors.min.js。浏览器可由 `--chrome` 指定。模型需要 DisplayInfo。示例 [b03.json](../examples/live/b03.json) 只描述探针，换角色要更新图层、活动范围和机位。回放读本地模型，包含物理时必须能加载。
- 输入可为求解结果、等字段的 60 Hz 数值字典数组，或每步都有点的 60 Hz 线性、阶梯参数曲线。拒绝未知、越界或直接驱动物理输出的通道。预热 180 步，结束持姿 120 步。`--frames` 是回放的零基点号。gallery 核验视频和输入摘要，配最近源帧并显示有符号时间差。只对齐时间，构图仍需校准。
- watch 的 box 用静止态归一化画布框选顶点。记录透明度相对静止态的最大差、位移、开关物理的几何差、去平移的二阶差、最后 12 步相邻位移。response_px 为最低响应，其余阈值按上限。未给阈值时只测量。翻面按非透明网格相对静止三角形的方向判断，遮挡、透明纹素和局部退化仍需肉眼分辨。
- switches 检查下放、抬起、过渡三层的承接和实体互斥。layer_pairs 支持 observe、exclusive、top。共同启用只代表两层不透明度均达到 0.01。`--hide` 另存同一拍的逐层关闭图和 ablation.html，采用预乘 RGBA 任一通道差大于 8 计数。没有像素差也只能说明这组机位和帧上未见贡献。
- replay 不加 strict 会保留诊断结果并正常返回，加 strict 后发现问题退出 1。compare 要求驱动、采样、相机、探针、运行库和检查配置一致。它给出峰值差和共同截图帧，不能自动选择赢家。换网格时要单独确认取样点可比。

## 独立迭代与封档

同一基准分别做材料、几何和物理试件。每件记录一个主要变量、预期变化、撤回条件、旧问题最明显的帧和邻近姿态。先看原速，再看去回、过中、急停、长停与斜向。仅在单项有益且未破坏其他项后合并。合并版重新跑原轨和一组未参与调参的输入。若发现底图残影，退回拆层，别再加一个物理参数去掩盖。

封档写明批准用途、输入和模型版本、已测机位、失败区间、未测环境、可回退版本。只公开工具、判断和可匿名复用的配置。角色素材、录音、参考片、工程、数据库与带图审计页留在本地。
