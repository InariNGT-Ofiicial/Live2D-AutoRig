# 可配置的分件采样、运动与回归实验

[制作工作流](workflow.md) · [源代码](../rig_lab/) · [合成配置](../examples/research/) · [已有模型的回放](research.md)

用 [Python 3.12 环境](../README.md#准备环境) 在仓库根目录运行。图层名、参数 ID、坐标、角度、物理输入与文件配对都放在 JSON 中。几何计算不读角色素材，不调用在线服务。`autorig.py` 原有的绑定和导出流程保持独立。

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -m rig_lab sampling examples/research/sampling.json --out build/budget
& $py -m rig_lab transfer examples/research/transfer.json --out build/transfer
& $py -m rig_lab transfer examples/research/transfer-xy.json --out build/transfer-xy
& $py -m rig_lab pitch examples/research/pitch.json --out build/pitch
& $py -m rig_lab bend examples/research/bend.json --out build/bend
& $py -m rig_lab contact examples/research/contact.json --out build/contact
& $py -m rig_lab coverage examples/research/coverage.json --out build/coverage
```

每条命令需要一个新目录，结果文件与子命令同名。先用合成数据理解字段，再复制 JSON 并换成自己的值。计算使用左上原点、向右和向下为正的坐标系。`pitch` 与 `contact` 输出供绑定或播放器使用的数据，不会自动写进 MOC3。

## 分件采样与多姿态移植

- [拆件补画与 8K 回拼](detail-assembly.md)用 `sampling` 比较各档画幅的逐件像素预算，可另填高光、睫毛等局部实测尺寸。有原始回件时，加 `--tiles` 直接输出去补边的目标尺寸裁片。
- [THA4 双轴蒸馏](tha4.md)用 `transfer` 读取配准后的正向网格和原模型顶点轨迹。[双轴样例](../examples/research/transfer-xy.json)指定 `"mode": "xy"`，同时拟合横转、俯仰和斜向姿态，输出水平、纵向两组增量。打开 `build/transfer-xy/transfer.json` 的 `validation` 可以比较三种方案在留出姿态上的误差。
- 已有满意的横转时，沿用[只移植俯仰的样例](../examples/research/transfer.json)。省略 `mode` 时会按横转位置分别拟合纵向增量。只有一个姿态的手标点时，可用下面的 `pitch`。

## 拟合俯仰差值

当横转看起来正确、抬头时五官却跟不上脸时，分别在参考与当前模型上固定同一个横转角。各取零俯仰及目标俯仰两张图，对齐画幅和比例，记录同一材料点的位置。横转或俯仰不同的姿态分开拟合。

[输入样例](../examples/research/pitch.json)中 `bounds` 为控制网格的左、上、宽、高，`cells` 为行列格数。`samples` 每行依次为当前目标姿态的点坐标 x、y，当前模型的零俯仰 y、目标俯仰 y，参考模型的零俯仰 y、目标俯仰 y，最后一项是正权重。权重较高的点对结果影响更大。

拟合目标为 `(参考目标 y − 参考零位 y) − (当前目标 y − 当前零位 y)`。对每个采样点使用邻近四个控制点的双线性权重，`smooth` 控制相邻点的一阶和二阶差分惩罚。输出 `dy` 是从上到下、从左到右排列的纵向增量，单位与输入一致。样例使用 2 × 3 个格子，输出 3 × 4 个控制点。只把增量加到原有父级的纵向控制，不再叠加一次原俯仰。拟合点残差降低后，还应检查未参与拟合的斜角姿态和头颈遮挡。

## 局部弯曲

先确定有支撑的根部和自由端。[输入样例](../examples/research/bend.json)使用向左伸出的翼片，参数也适用于独立发束。`size` 给出部件的宽高，用来保持长宽比。`root`、`tip` 和离线 `mesh.vertices` 均相对网格自身包围框归一化。`triangles` 采用从零开始的顶点索引。`hold` 锁住靠根一段，`power` 控制弯曲向末端集中的程度，`degrees` 是末端目标角。

每侧从中性位线性插到端点时，三角形的有向面积比是二次函数。脚本检查整个区间内的最小值，必要时等比例缩小位移，直到不低于 `min_area_ratio`。查看输出的 `scale` 和 `min_area_ratio`。此界限只约束局部线性插值，父级联动后还要回读。

### 在可编辑工程上试用

以下命令使用本机 PSD2Live 3.6.7 和仓库自带的六层合成角色。`tools/reproduce.py` 在本地模拟规划和拆层服务。输出工程和运行包写入新目录。

```powershell
& $py -X utf8 tools/reproduce.py --mascot-out build/lab
& $py -X utf8 -m rig_lab bend examples/research/bend.json --project build/lab/export/portrait.psd2live --out build/lab/bend
```

`--project` 从编辑器读取真实拓扑，忽略示例中的 `mesh`。选择唯一的 `layer`，要求该网格还没有自己的关键形，可以保留父级绑定。指定未使用的 `parameter`，工具会在 −1、0、+1 写入局部弯曲，另存 `bend.psd2live` 并导出 `runtime/`。本步骤不会把原来的宿主配置和自制动作一起复制过来。

可删去整个 `physics`，只建立手动参数。启用时，`id` 是新物理组，`drivers` 引用已有参数，权重绝对值之和为 100。这里按 PSD2Live 的 X 通道约定，正权重设输入反射，负 `scale` 设输出反射。`length`、`delay`、`mobility` 和 `acceleration` 控制单段摆动。不同材质需要分别调参。

编辑器分批写入顶点时，会按上一批生成的包围框换算下一批位移。脚本在每一批开始前重新换算。验证时要看导出后的顶点，尤其要抽查位于不同批次的点。

## 求解支撑位置

[输入样例](../examples/research/contact.json)中的 `tracks` 可以同时描述多个支撑物。每条轨迹的 `outlines` 把俯仰角映射到以投影支点为原点的可见轮廓。可从自制三维投影或手绘差分取得。`keys` 每行依次为秒数、可见轮廓的水平中心、期望底边、俯仰角、平面旋转角、锁定权重和缩放倍率。

脚本用保形分段三次插值采样，选取最接近的投影角。播放器按输出顺序先做水平镜像和等比缩放，再绕支点旋转 `roll` 度，最后加 `offset`。`clearance` 是变换后底边到地面的距离。锁定为 1 时贴地，其他时间限制穿地。水平中心由轨迹控制，要静止就让支撑区间内的中心保持不变。输出含最后一个关键时刻，非整帧末尾依照 `t` 播放。

这一步没有生成投影视图、腿部网格或阴影。用脚底可见像素复查支撑段，检查挑选相邻投影角时的遮挡跳变。

## 检查贴图与三角形

[离线样例](../examples/research/coverage.json)给出独立参考切片的 Alpha、图集尺寸、切片在图集中的左上角 `origin`、顶点 UV 和三角形。UV 的 V 轴向上，像素坐标向下。`regions` 内的矩形相对切片，左上包含、右下排除。统计 Alpha **大于** `alpha_gt` 的像素，以像素中心落入任一三角形为覆盖。任一检查区没有有效像素时会报错。

用本机 [Web 运行库和 Playwright](../README.md#验证) 直接检查上一节导出的机械翼片，配置须放在 `build/lab` 以便按相对路径找到独立的原裁片。

```powershell
Copy-Item examples/research/coverage-live.json build/lab/
& $py -X utf8 -m rig_lab coverage build/lab/coverage-live.json --model build/lab/bend/runtime/portrait.model3.json --vendor vendor --out build/lab/check
```

[运行包配置](../examples/research/coverage-live.json)的 `layers` 按唯一绘制对象名称或 ID 查找。`alpha` 可以指向透明 PNG，`trim_transparent` 会裁去完全透明的外边。`origin` 是这一版图集的实测值，重新排图后要重新登记。输入应与图集中的切片等大、同方向，图集有旋转或缩放时先换算。参考图应独立于待查网格。

`grid` 对各参数值取笛卡尔积。也可以用 `poses` 追加一系列参数字典。检查相对中性位的翻面、塌缩和最小面积比。`sweep` 为 `null` 表示没有测姿态。检查包含被遮挡的几何，不能单凭结果断定画面上一定出现缺口。报告列出首个漏点、最差姿态和三角形编号。发现漏盖、塌缩或翻折时保留报告并返回退出码 1。

## 核对两版输入与产物

[对照清单](../examples/research/review.json)将本轮问题、两版标签、文件配对和人工观察项放在一起。路径相对清单所在目录。以下例子沿用机械翼片工程。

```powershell
Copy-Item examples/research/review.json build/lab/
& $py -X utf8 -m rig_lab review build/lab/review.json --out build/lab/review
```

`fixed` 要求两份文件逐字节相同，`changed` 要求确实改变，`inspect` 只登记 SHA-256。文件不符合预期时会写出 `mismatches` 并返回退出码 1。报告的 `decision` 保持空值。人工审看时在副本记录选用范围、具体帧、余留问题和回退位置。文件校验不能判断美术质量。

## 实验记录与可复现范围

| 验证材料 | 核对结果 | 如何理解 |
| --- | --- | --- |
| 随仓六层合成模型 | 翼片 52 个顶点，弯曲两端根部锁定区最大位移为 0。检查 7,845 个参考像素，未见漏盖。15 组横转和弯曲组合下最小面积比约 0.961 | 可用上方工程与运行包命令复测。切片和模型使用本地模拟服务生成 |
| 制作工程的头部采样 | 同一组 170 个脸部顶点，9 个横转位置和 11 个俯仰位置。公开求解器与保存到小数点后五位的控制点记录，最大差值小于 0.00001 像素 | 检查数值移植是否一致，未评判角色相似度 |
| 轮廓修订前后 | 固定新切片，三个区域的漏盖像素分别从 245、235、24 降至 0。两处网格在 1,729 组头部姿态中未检出翻面或塌缩 | 查的是指定区域和姿态，尚需观察蒙版、接缝和遮挡 |
| 交互场景的历史回放 | 两段动作共 241 个支撑时刻，左右可见底边各自的像素高度极差为 0 | 来自完整播放器的接触抽检。公开工具提供轮廓定位算法，独立原生模型不包含该网页效果 |

[下颌与鬓发的修边对照](showcase.md#悬浮值班)和[离座落地的连续画面](showcase.md#白兔迎春)展示了最后两项检查对应的效果。仓库不附制作工程、角色源文件、动作录制、第三方模型或运行库。使用自己的素材复测时，重新确定姿态、图集位置、接触点与审看标准。
