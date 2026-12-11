# PSD2Live and Cubism rigging notes

These notes cover the v2.4–2.6 workflows. Check the [AutoRig implementation](../../../../autorig.py) and the exported model when changing editor versions or character geometry.

## Deformer hierarchy

- **Warp translation jumps.** Nested warp translations have been observed to scale with parent width on export. Where a child warp expects canvas pixels, interpose a `canvas_rotation` anchor such as `Grav_*` or a zero-angle `Anchor_*`. Compare the saved project and the exported runtime at identical parameter values.
- **Construction order.** In the optional parallax chain, create gravity counter-rotation, parent warp, pendulum rotation and tail warp in that order (`Grav_* → Warp9Ax_* → Joint* → WarpTail_*`). A new warp wrapping an existing rotation can strip its keyforms. Omit stages that do not apply.
- **Scaling origins.** A non-unit scale can produce a one-sided translation. Check both extremes in the exported runtime. A warp that directly wraps facial artwork uses portrait coordinates. A warp around another rotation uses the child’s local frame. The second parallax turn adds translation only.
- **Nose geometry.** If wrapping `DeformNoseShapeBoth` produces `GEOMETRY_NEW_DEGENERATE`, target the nose mesh directly and inspect the resulting geometry.

## Choosing and checking a turn

Start from the same PSD and neutral frame for each comparison. With [planar inspection](../../../../head_motion.py), preserve gaze, blink, mouth, Z tilt and physics. In `preview/runtime.json`, `planar_max_vertex_delta` is the largest coordinate change across nine X/Y inputs, measured in model units with physics paused. An active hair simulation may still react to input.

For [cylindrical X](../../../../cylindrical_x_rig.py), evaluate the face, eyes, brows, nose, mouth and bangs at five yaw inputs. At an input of 30, the v2 projection turns 13.8° and limits near-side widening with a linear scale of 1.022. Compare each iris with its own rest width and inspect the 0.65° neck follow. Inspect the far eye, temple seam, nose lead and hanging ornaments. Apply separate mesh warps to a bow and ribbon that already have different parents. Pitch stays locked.

For [depth-based parallax](../../../../head_motion.py), measure the face before tuning horizontal and vertical amplitudes. The five chin weights taper the jaw motion. Keep a shared depth for eyes and brows. Wrap ornaments before creating their separate joints. With either turn method, compare `turn_center_dx_px` in `preview/runtime.json` against the rest pose. Check both signs and inspect the actual artwork for drift. The ±60 labels combine two control values and do not measure physical rotation.

## Nine-pose head motion

[fit_grid.py](../../../../fit_grid.py) registers the torso, smooths displacement with sigma 26, mirrors left and right flow, and samples a 9×9 control lattice for 8×8 cells. The neutral cell should stay fixed.

- Check `fields` for nine finite displacement grids and safe triangles. A `stats` entry with `fold_factor` below 1 indicates that displacement was reduced to prevent folding. Inspect that pose and its neighbours. Compare `reg_shift_px` on both sides and look at `aligned_cells/` for shoulder or scale drift.
- The [default configuration](../../../../rig.json) uses `head_flow_scale = 0.92` and `enable_9axis_parallax = false`. Check that `diagnostics.head_flow_applied` is true when flow was requested. Avoid stacking a second full-strength jaw deformation on top of the head warp.
- With face anchoring enabled, inspect the native face contour, eyes, brows, nose and mouth at the rest key and both extremes. Watch for double displacement and textureless skin shearing in close crops. Mirroring can suppress real asymmetry. Check the character's distinctive side directly.

## Gravity and two-segment physics

Use [rig_plan.py](../../../../rig_plan.py) to interpret per-layer choices. A pivot `[u, v]` is relative to the visible part's bounding box, with the top left at `[0, 0]`. Find the actual attachment point in the art. Set `head` for headwear and `body` for clothing that follows the torso. Leave standard facial features on `auto` when their native deformer should handle the motion.

For a planned strand, mark its free end with `tip` in the same bounding box. Check the saved mesh inside its tail warp and compare root and tip displacement at the two parameter extremes. Without a marked tip the fitter selects the farther end along the mesh's long dimension. Include sideways and upward parts in testing. An independently head-parented detail can request `cylindrical_turn: project` or inherit its parent's turn. Use the generic swing/strand profiles for a new model. The [demo configuration](../../../../examples/demo/rig.json) retains the original per-part tuning.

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

The exporter adds three `Add` expressions, `smile_crescent`, `pout_puff` and `gentle_sad`, using available parameters. For eye openness starting at 1, −1 closes the eye and −0.22 lowers it to 0.78. Inspect each `.exp3.json` and test the expression with live tracking in the intended host. Editor-generated expressions may use other blend modes.

The default rig requests draw order 880 and 0.72 opacity at each brow key. Check `diagnostics.brow_opacity`, warnings and the rendered overlap with bangs. Set `translucent_brows_over_bangs` to false to retain imported opacity.

## Visual checklist

[preview.py](../../../../preview.py) writes pose sheets and `runtime.json` under the build's `preview/` directory. Compare them with the [illustrated examples](../../../../docs/walkthrough.md).

| Plate | Check |
| --- | --- |
| `planar_rest.jpg`, `planar_eyes.jpg`, `planar_mouth.jpg` | Compare the PSD and resting runtime, blink and gaze, then mouth form and openness with no head turn. |
| `cylindrical_full.jpg`, `cylindrical_face.jpg`, `cylindrical_blink_mouth.jpg` | Five isolated horizontal poses, with matching close-ups and a closed-eye speaking test. |
| `M2_9axis_3x3_grid.jpg` | Cheeks, eye and mouth attachment, hair roots and jaw seams at corner poses. |
| `M2_angleZ_gravity_strip.jpg` | Head and body tilt in both directions while the hair and tassels drape. |
| `v21_live_6pose.jpg` | No white or iris leaks during blinks. Compare smile eyes and speech. |
| `M2_side60_turn_strip.jpg` | If the extra turn module was built, inspect both side extremes. |
| `M2_vbridger_expressions.jpg` | If the required parameters exist, check MouthX, CheekPuff and both brow forms. |
| `M2_2seg_hair_scurve_step.jpg` | If tail warps exist, inspect delayed tips and rigid ornaments after a direction change. |

A successful project export confirms neither motion quality nor live tracking. Compare any host replay with the requested movement and check the return to neutral.
