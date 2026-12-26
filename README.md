# Live2D AutoRig

**从原画拆层到 Live2D 绑定与复测。** AutoRig 可以制作循环动态画和直播角色。已有 Cubism 模型时，也可以跳过建模，用同一段动作比较两个版本。

[使用场景](#使用场景) · [技术路线](#技术路线) · [制作流程](#制作流程) · [快速上手](#快速上手)

[![月见八千代 B03 实机回放。视线先转向一侧，头部随后跟上，急停时刘海回摆。点击查看模型实录。](docs/live/yachiyo-turn.gif)](#模型实录)

## 使用场景

| 手头的素材 | 适合的工作流 |
| --- | --- |
| 一张场景插画 | [制作动态画](docs/supervision.md#动态画)　保留原构图，让发丝、衣摆或灯穗循环摆动，生成网页预览。 |
| 角色立绘或透明分件 | [制作直播角色](docs/supervision.md#角色模型)　拆出可独立驱动的眼口、头发和衣装，导出工程与运行包。 |
| 分层 PSD 和同名 `.psd.json` | [直接绑定](docs/commands.md#直接建模)　从已有分层稿生成带网格、参数和物理配置的可编辑工程。 |
| 模型运行包和动作输入 | [同帧复测](docs/live.md#原生回放关层与同帧复测)　逐层关闭查找露缝或跳变的来源，比较两版模型的异常帧。 |

## 技术路线

**先决定哪些地方要动，再决定拆多少层。** 固定机位的动态画只让刘海轻摆，补齐发束移开后露出的额头就够了。直播角色要边转头边眨眼，藏在刘海下的眉尾、眼角和眼白也得画全。

- **拆层与补画**　多模态模型按动作规划裁切和层序，Nano Banana 3（NB3）拆件并补画遮挡区域。也可以[手工提供方案和透明 PNG](docs/supervision.md#离线使用)。
- **绑定与物理**　AutoRig 按图层和挂点调用 PSD2Live 生成可编辑工程。左右转头可选圆柱投影，加入俯仰可选分层视差或球面投影。已有九宫格姿态图时，也可以[从九向参考图拟合形变](docs/commands.md#选择头部动作)。
- **视频求解与回放**　参考图用来拟合姿态，视频用来还原运动节奏。标出关键姿态后，`live solve` 双向跟踪特征点，按原时间戳求解已标定的参数，输出 60 Hz 动作。[查看视频标定方法](docs/live.md#参考动作求解)

## 制作流程

以直播角色的刘海为例，四步检查它能否随头转动、自然回摆。

1. **先定动作。** 写下常用机位、转头范围和哪几束头发需要独立摆动。拿不准耳前短发该藏还是留，先查[57 条手工审美判断](docs/decisions.md)里的试验和反例。
2. **拆开看底图。** 暂时移开刘海，确认眉尾画全了，额头上也没有残留第二条发丝。用 [`live audit --viewer`](docs/live.md#材料与层间审计) 检查根尖连通、轮廓归属、错误重叠和移开后的缺口。
3. **拼回去再绑定。** 对照原画确认脸型、眼口与材质。严格入口 `live bind` 会先审计材料清单，未解决的冲突会阻止绑定。让[发根跟随网格上的挂点](docs/live.md#让根部跟随真实挂点)，跟随强度向发梢递减，保留末端回摆。
4. **用相同动作复测。** 固定机位和输入，检查转过正面、突然停下和回到原位的过程。八千代的 57 道试模题中，有 19 道只在中间姿态看得出差异，包含刻意构造的反例。[查看试模与取舍](docs/live-history.md)

## 快速上手

在仓库根目录打开 PowerShell，用 Python 3.12 运行下面两条命令。只查案例和生成计划时，无需安装编辑器、配置 API 或准备角色素材。

```powershell
python -X utf8 -m live_workflow rules 错误重叠 --limit 1
python -X utf8 -m live_workflow plan examples/live/plan.json --out build/first-plan
```

第一条返回项目案例 `#102`，解释为什么正面拼好后，转头仍会露出旧发丝。第二条生成 `build/first-plan/plan.md`，列出每件材料的挂点、移开后要检查的区域和撤回条件。复跑时换用空目录。

准备实际制作时，先看[安装与命令参考](docs/commands.md#准备环境)。原生导出使用 Windows x64 和 PSD2Live 3.6.7。运行包回放另需 Playwright、Chromium 和 Cubism Web 运行库。调用在线模型前请先核对外发素材和[预计请求数](docs/commands.md#先看方案再拆层)。

## 模型实录

<table>
<tr>
<td width="50%"><a href="docs/live-history.md"><img src="docs/live/yachiyo-sleeve.gif" width="100%" alt="八千代抬起画面右侧的衣袖，切换颜文字眼后收手"></a></td>
<td width="50%"><a href="docs/showcase.md#月航"><img src="docs/live/laffey-stage.gif" width="100%" alt="拉菲Ⅱ持麦转身，双马尾、裙摆与舰装跟随"></a></td>
</tr>
<tr>
<td valign="top"><a href="docs/live-history.md"><strong>八千代 B03 · 直播半身</strong></a><br>看抬袖时的手势衔接，以及放下后发丝和腰饰何时停稳。</td>
<td valign="top"><a href="docs/showcase.md#月航"><strong>拉菲Ⅱ L04 · 全身演唱</strong></a><br>以持麦手和脚底为参照，看重心转移时双马尾和舰装的跟随。</td>
</tr>
</table>

以上动图来自经过人工精修的非官方同人模型，以 60 Hz 驱动模型物理，采样为 20 fps。仓库提供代码、文档和示例配置，角色原画、模型、音频与第三方运行库需自行准备。

## 深入阅读

- **制作**　[制作与排查手册](docs/workflow.md) · [建模过程图解](docs/walkthrough.md) · [直播模型实操](docs/live.md) · [更多作品](docs/showcase.md)
- **研究**　[8K 分件精绘](docs/detail-assembly.md) · [THA4 转头实验](docs/tha4.md) · [AutoLoop](docs/autoloop.md) · [动作压力测试](docs/research.md) · [Rig Lab](docs/rig-lab.md)
- **复用**　[14 条工程案例](examples/live/cases.json) · [随仓 Skill](docs/commands.md#使用随仓-skill) · [离线验证](docs/commands.md#验证) · [社区项目](docs/commands.md#社区生态与相关项目)

已有分层 PSD 也可以用 [LivLiv Player](https://livliv-dev.github.io/player/example/import.html) 在浏览器里预览。感谢 LivLiv 社区将 AutoRig 纳入[兼容生态](https://github.com/livliv-dev/player#plays-well-with)。

## 许可

原创代码与文档采用 [MIT 许可证](LICENSE)。演示动图、截图、角色设定、原画、模型与音频不在 MIT 授权范围内。第三方工具与运行库遵循各自许可。
