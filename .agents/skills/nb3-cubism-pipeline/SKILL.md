---
name: nb3-cubism-pipeline
description: >-
  Plan a fixed-camera Live2D illustration loop or a reusable character rig. Review rough layers
  with a vision LLM and refine local seams. 适用于 Live2D 动态画、角色模型、粗图监制和局部精修。
  Use Live2D AutoRig to plan character-specific layers from a portrait and motion brief,
  prepare Nano Banana 3 transparent parts, validate a layered PSD, choose planar, cylindrical,
  parallax, spherical XY or grid-based head motion, or inspect a PSD2Live Cubism export. 适用于定妆图拆层、
  分层 PSD 建模、网格与物理绑定、九向转头、甩发物理、口型、接地与 UV 漏盖检查、
  拆件补画与 8K 精细化、THA4 双轴转头与俯仰移植、同动作压力测试和 Live2D 版本迭代与封板。
---

# NB3 → PSD2Live → Cubism

For a live character, start with `docs/live.md` and `python autorig.py live --help`.
Use a human-approved artwork for the intended framing. Plan by independent movement and
occlusion. Assign each contour once. Audit complete returns and the assembled PSD including
hidden pieces. Check both duplicated detail and clean coverage after relative movement.
Use `live bind` for a new conventional character build. For a video-guided experiment
use the audited PSD and a calibrated take. Do not stack independent head drivers.
Recheck native motion, cuts, returns and single-layer ablations before recommending a merge.
Keep art, video, browser libraries and visual audit output local.

Run commands from the repository root containing `autorig.py`, `planner.py` and `rig.json`. Follow the [environment setup](../../../docs/commands.md#准备环境) for Python 3.12 and Windows x64. Set `$py = ".\.venv\Scripts\python.exe"` in PowerShell. Export requires PSD2Live, set `PSD2LIVE_EXE` to its executable. Planning and PSD assembly can run without the editor.

Start from the most complete input available. For an existing PSD with its matching `.psd.json` sidecar, begin at the PSD check in stage 2. For an existing runtime, go to stage 5. Use fresh build directories for revisions and keep original parts intact.

For production planning, iterative reviews or a release, follow the [artwork-to-delivery workflow](../../../docs/workflow.md). Identify the target first. A live portrait, a full-body performance, a browser interaction and a standalone runtime require different evidence. If the user asks only for a plan, outline the test and stop before generating assets or running it.

## 1. Choose the output before planning

Use the [two routes and supervised review](../../../docs/supervision.md). For a fixed-composition illustration use `--route illustration`, keep the approved pose and camera, and plan a clean plate under moving details. The fixed bottom `background` can be opaque RGBA. Use `motion` for translation, pivoted rotation and integer cycles. After stage 2, preview `illustration.html` and check both motion extremes and the loop seam. Use `--native-loop` for a PSD2Live project and Cubism Idle motion. Check the native scene separately. Skip the character head drivers, expressions and tracking tests.

For a reusable character, use `--route character` as in the following examples. Retain the same image, route, intent and output directory through review.

Review new artwork as a standalone illustration before preparing crops. Record which version and use the artist selected. Keep originals and denoised variants separate. A choice of face or clothing covers only that aspect. For a new revision freeze one baseline, pilot the most difficult overlap on one side, then expand after checking its reconstruction and motion.

Use a neutral front view as the common reference. This project uses ImageGen 2.6 for the portrait and Nano Banana 3 (NB3) to isolate parts and paint hidden continuations. A video reference can inform timing. Portrait and video generation are outside these commands.

Inspect the image and the requested motions. Decide which parts must move independently, what they uncover and which painted details can stay together. Preserve asymmetry. Derive the number, bounding boxes and order of layers from this character. The [demo](../../../docs/walkthrough.md) is one example.

For high-resolution work, follow [detail painting and 8K assembly](../../../docs/detail-assembly.md). Budget pixels per visible feature and separate new brushwork from painted continuations. Run `python -m rig_lab sampling` with the appropriate config and a new output directory. Keep raw returns. With `--tiles`, place the resulting tiles at their reported target rectangles in a separate layered document. Check a same-size whole-image enlargement, the reconstructed face and the exported atlas.

For motion reference, follow the [THA4 study](../../../docs/tha4.md). Compare fixed-input renders and matched nose travel. Use `python -m rig_lab transfer` on registered forward grids and tracked mesh points. To preserve yaw, use the default pitch mode and check zero correction at every level turn. For joint yaw and pitch, use [the xy example](../../../examples/research/transfer-xy.json), check zero correction at the frontal pose and compare held-out poses. Verify near-neutral response, diagonal chin clearance, expression controls and dynamics on an exported copy.

```powershell
$goal = "Blink, speak and turn the head. Keep rigid ornaments attached."
$job = @("--image", "inputs/neutral.png", "--route", "character", "--intent", $goal, "--out", "build/parts")
& $py -X utf8 autorig.py @job --stop-after plan
```

Replace the example goal with the user's brief. This offline command writes `build/parts/nb3/portrait.png` and `instructions.txt`. Inspect both, follow the generated JSON contract, and save the full plan as `inputs/plan.json`. Use the [NB3 protocol](references/nb3-native-rgba-protocol.md) for prompts, crop alignment, visibility, mesh and physics decisions.

```powershell
& $py -X utf8 autorig.py @job --plan inputs/plan.json --stop-after plan
```

Review `nb3/plan.json`, `crops/` and `requests.json` under this build. Check overlap margins, independent left/right motion and the number of missing parts. If using an authorized external vision planner instead, add `--llm` to the first command and skip the manual JSON step. See [service configuration](../../../docs/commands.md#连接模型). The planner receives the full image and brief. NB3 receives the individual crops and prompts. Use network options only within the user's authorized services and budget.

## 2. Supervise the rough layers, then assemble and check the PSD

Put matching transparent PNGs in `build/parts/nb3/parts/` using the output names in `requests.json`. For authorized online generation, add `--nb3` to the following command and set `--max-requests` to the agreed request budget. The budget limits calls, not the plan. Keep the portrait, goal and directory consistent when resuming.

```powershell
& $py -X utf8 autorig.py @job --stop-after review
```

Inspect `nb3/review/boards/` with the matching instructions. Add `--focus L T R B` in 0..1000 canvas units for a known defect. Check both light and dark mattes, source and reassembly. At a shoulder, separate the overlapping hair, clothing and skin before assigning a stray line to a layer. Preserve fine brushwork. Record screen side, evidence and an action per layer in `decisions.json`. With permission, `--supervise` sends pending boards to the vision planner within `--max-reviews`.

Resolve pending and manual rows. For repairs check the box in the full padded layer, supply a same-size PNG in `review/edits/` or explicitly authorize NB3 via `--refine` and a request limit. Repeat the local review command. Compare `before/`, `after/` and `after.png`. Use `--accept-review` only after the creator selects the result. For illustration replace the reference with the scene and omit `--stop-after psd` to get the loop.

```powershell
& $py -X utf8 autorig.py @job --ref inputs/neutral.png --accept-review --stop-after psd
```

Inspect `layers/rest.png`, `layers/layer_fit.json`, `qa_gate/QA_gate_report.json` and the 5× difference heatmap. For an existing PSD, use its path in place of the example below. Supply `--ref` only for a matching neutral image. Without it the check is structural.

```powershell
& $py -X utf8 qa.py --psd build/parts/layers/portrait.psd --ref inputs/neutral.png --out build/check
```

Resolve failed checks before export. For a revised plan in a fresh output directory, pass `--plan inputs/revised.json --reuse-parts build/parts/nb3` with the same image to reuse matching generation requests.

## 3. Choose a head motion method

Compare the approved portrait, the neutral reconstruction and the intended viewing size before tuning motion. For turns, lock the framing, expression and input angles. Evaluate identity and line quality before comparing movement. If yaw already works, use the [vertical residual fit](../../../docs/rig-lab.md#拟合俯仰差值) separately at each yaw. Check subtle turns and oblique extremes, including chin clearance.

Choose from the requested movements and [available evidence](../../../docs/commands.md#选择头部动作). For a front-facing blink, gaze, mouth or tilt check, use `--head-mode planar`. For a horizontal turn with changing eye widths, use `--head-mode cylindrical-x`. For yaw and pitch without a grid, use `--head-mode parallax`. For a joint yaw/pitch grid with adaptive eyelids and gravity along vertical locks, use `--head-mode spherical-xy`. All three turn modes require a named `face` layer. For these four modes skip grid fitting and **replace** the entire `--flow build/flow/flow.json` pair in stage 4 with the chosen option. Omit both options for the default editor rig. Give each comparison its own output directory.

For a matching square PSD and nine-pose reference, use a square grid with the neutral view in the middle, X from −30 to +30 across columns, Y from +30 to −30 down rows. Lock the shoulders, framing and scale. Use a clean white background without labels or borders. Set `--size` to the actual square PSD side in pixels.

```powershell
& $py -X utf8 fit_grid.py --grid inputs/poses.png --size 1280 --out build/flow
```

Inspect `aligned_cells/`, registration shifts and the nine lattice checks in `build/flow/flow.json`. Follow the [rigging notes](references/cubism-rig-laws.md) for folding, gravity compensation and motion limits.

## 4. Rig and export

```powershell
& $py -X utf8 autorig.py --psd build/parts/layers/portrait.psd --ref inputs/neutral.png --flow build/flow/flow.json --overrides rig.json --out build/rig
```

Check `summary.json` for `diagnostics.head_mode`, applied mesh, parent, physics and turn modules, warnings and actual texture sizes. Verify `SHA256SUMS.json` against `runtime_4k/`. Deliver the editable `.psd2live` project and the entire runtime directory when requested. The directory name alone does not guarantee a single 4096×4096 atlas. This command does not export `.cmo3`.

## 5. Verify the rendered motion

For local faults choose the matching [geometry experiment](../../../docs/rig-lab.md). Use `bend` on an unkeyed child mesh to isolate tip motion, `contact` for projected support outlines and `coverage` for a new cutout against an old and a revised mesh. Replace fixture names, units, atlas origins and driver IDs in a copy of the JSON. Read the exported vertices back and verify visible pixels in the actual viewer.

With the [preview dependencies](../../../docs/commands.md#验证) available, run the following command and inspect the generated plates in `build/rig/preview/`.

```powershell
& $py -X utf8 preview.py --build build/rig --vendor vendor
```

Check the eyes, speaking mouth, hair roots, jawline, tilted hair and any optional expression or physics plates using the [visual checklist](references/cubism-rig-laws.md#visual-checklist). Distinguish structural checks, rendered poses and host tracking in the report. If a 30 fps performance reference is available, compare blinks, mouth timing and recovery in the intended host. State which checks actually ran.

## 6. Repeat a stress test

Use the [replay and tuning guide](../../../docs/research.md) for the continuous 28-second blink, turn, hair whip and speech test. Run `stress.py` with the model and local Web libraries. Record a baseline before tuning, keep the same audio and seam definitions, and use `compare_stress.py` to locate added or cleared warnings. Review the actual frames around hard stops. Report missing measurements separately from clean ones. Only apply `detail_layers.py` to dedicated, separated overlays and `hair_physics.py` to compatible 60 Hz chains in a dedicated runtime directory. Keep the source project and approved runtime unchanged.

## 7. Iterate and hand off

Change one main variable per iteration. Use the [review manifest](../../../docs/rig-lab.md#核对两版输入与产物) to identify drift in controls. Compare synchronized normal-speed and slow playback. Record a concrete frame, the issue, the selected scope and what to retain or revert. Keep the protected baseline until a reviewer selects its replacement. Never infer visual acceptance from a file hash.

For passive motion, exclude the destination channels from recorded inputs. Distinguish authored clips, recorded tracking replay, host playback and a live camera test. Load the native package separately from the browser scene and list any viewer-only effects. Keep editable sources, test inputs, runtime, host configuration and rollback instructions distinct. Restore the archive to an empty directory before reporting it as recoverable.
