# PSD2Live and Cubism rigging notes

These notes collect failure modes observed in the original v2.4 workflow. Check the actual [AutoRig implementation](../../../../autorig.py) and the exported model when changing editor versions or character geometry.

## Deformer hierarchy

- **Warp translation jumps.** Nested warp translations have been observed to scale with parent width on export. Where a child warp expects canvas pixels, interpose a `canvas_rotation` anchor such as `Grav_*` or a zero-angle `Anchor_*`. Compare the saved project and the exported runtime at identical parameter values.
- **Construction order.** In the optional parallax chain, create gravity counter-rotation, parent warp, pendulum rotation and tail warp in that order (`Grav_* → Warp9Ax_* → Joint* → WarpTail_*`). A new warp wrapping an existing rotation can strip its keyforms. Omit stages that do not apply.
- **Scaling origins.** A non-unit horizontal scale about a nonzero origin can shift vertices by `origin.x * (1 - sx)`. Use a zero-origin scaling anchor or translation only above a rotating child.
- **Nose geometry.** If wrapping `DeformNoseShapeBoth` produces `GEOMETRY_NEW_DEGENERATE`, target the nose mesh directly and inspect the resulting geometry.

## Nine-pose head motion

[fit_grid.py](../../../../fit_grid.py) registers the torso, smooths displacement with sigma 26, mirrors left and right flow, and samples a 9×9 control lattice for 8×8 cells. The neutral cell should stay fixed.

- Check `fields` for nine finite displacement grids and safe triangles. A `stats` entry with `fold_factor` below 1 indicates that displacement was reduced to prevent folding. Inspect that pose and its neighbours. Compare `reg_shift_px` on both sides and look at `aligned_cells/` for shoulder or scale drift.
- The [default configuration](../../../../rig.json) uses `head_flow_scale = 0.92` and `enable_9axis_parallax = false`. Check that `diagnostics.head_flow_applied` is true when flow was requested. Avoid stacking a second full-strength jaw deformation on top of the head warp.
- With face anchoring enabled, inspect the native face contour, eyes, brows, nose and mouth at the rest key and both extremes. Watch for double displacement and textureless skin shearing in close crops. Mirroring can suppress real asymmetry. Check the character's distinctive side directly.

## Gravity and two-segment physics

Use [rig_plan.py](../../../../rig_plan.py) to interpret per-layer choices. A pivot `[u, v]` is relative to the visible part's bounding box, with the top left at `[0, 0]`. Find the actual attachment point in the art. Set `head` for headwear and `body` for clothing that follows the torso. Leave standard facial features on `auto` when their native deformer should handle the motion.

The counter-rotation for head-attached strands uses the following angle. Body-only gravity drops the head term.

```text
-gravity_ratio * (head_z_deg * ParamAngleZ / 30 + body_z_deg * ParamBodyAngleZ / 10)
```

Use these examples from the original rig as starting points. Tune them to the garment, hair stiffness and pose range.

| Part | Example gravity ratio | Motion to inspect |
| --- | ---: | --- |
| Long outer hair | 0.96–1.05 | Tips should fall downwards while roots follow the head. |
| Back hair, hanging ribbon or collar tie | 0.65–0.85 | Confirm the correct head or torso driver. |
| Cheek locks and bangs | 0.46 and 0.22 | Keep the roots attached without pulling through the face. |
| Rigid clips | 0 | Follow the head without independent drape. |

For rigid metal tassels, use `swing` around the suspension point. The original example used 4.8 degrees. For a flexible lock, `strand` uses a second segment and tip bending when `enable_2seg_hair` is active. Use `fixed` to suppress extra swing. Check `planned_physics`, `gravity_strands`, `s_curve_2seg_tails` and the actual outputs in the exported physics file.

## Expressions and draw order

The original workflow recommends additive expressions when face tracking must remain active. For an eye-open parameter with default 1, an additive value of −1 closes it. The current exporter's extra expressions use `Overwrite`. Inspect each `.exp3.json` and test blinking while the expression is active before claiming additive tracking.

The public pipeline attempts draw order 880 for the brows. The original 0.72 translucent-brow treatment was an artistic choice. Verify the rendered overlap with the bangs rather than assuming a fixed opacity setting is available.

## Visual checklist

[preview.py](../../../../preview.py) writes pose sheets and `runtime.json` under the build's `preview/` directory. Compare them with the [illustrated examples](../../../../docs/walkthrough.md).

| Plate | Check |
| --- | --- |
| `M2_9axis_3x3_grid.jpg` | Cheeks, eye and mouth attachment, hair roots and jaw seams at corner poses. |
| `M2_angleZ_gravity_strip.jpg` | Head and body tilt in both directions while the hair and tassels drape. |
| `v21_live_6pose.jpg` | No white or iris leaks during blinks. Compare smile eyes and speech. |
| `M2_side60_turn_strip.jpg` | If the extra turn module was built, inspect both side extremes. |
| `M2_vbridger_expressions.jpg` | If the required parameters exist, check MouthX, CheekPuff and both brow forms. |
| `M2_2seg_hair_scurve_step.jpg` | If tail warps exist, inspect delayed tips and rigid ornaments after a direction change. |

A successful project export confirms neither motion quality nor live tracking. Compare any host replay with the requested movement and check the return to neutral.
