import unittest

from planner import validate_rig
from rig_plan import apply_physics, physics_profiles
from strand_rig import infer_tip, tail_operations


class StrandTests(unittest.TestCase):
    def test_plan_controls_motion_without_semantic_keys_or_order_dependencies(self):
        vane = dict(parent="head", mesh="dense", physics="strand", pivot=[1, .5], tip=[0, .5], max_deg=4)
        bolt = dict(parent="body", mesh="auto", physics="fixed")
        def bind(plan, mode="name"):
            pivots, candidates, config = {}, [], {}
            info = apply_physics(plan, {"vane": (20, 40, 100, 60)}, pivots, candidates, config,
                                 physics_profiles({"physics_profiles": {"strand": {"scale": .73}}}), mode)
            self.assertEqual(config[candidates[0][3]]["scale"], .73)
            self.assertEqual(pivots[candidates[0][1]], [100, 50])
            return info["vane"]["parameter"]
        self.assertEqual(bind({"vane": vane}), bind({"bolt": bolt, "vane": vane}))
        self.assertEqual(bind({"bolt": bolt, "vane": vane}, "legacy-order"), "ParamPlanned2")
        for extra in (dict(tip=[1,.5]), dict(tip=[-.1,.5]), dict(physics="swing"), dict(parent="body", cylindrical_turn="project")):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                validate_rig({**vane, **extra})
        with self.assertRaisesRegex(ValueError, "2 entries"):
            physics_profiles({"physics_profiles": {"strand": {"delay": [.8]}}})

    def test_sideways_and_upward_strands_bend_across_the_axis_at_the_free_end(self):
        for wh, root, tip, fixed_index, tip_index, axis in [
            ((160, 40), [1,.5], [0,.5], 5, 3, 1),
            ((60, 170), [.5,1], [.5,0], 7, 1, 0),
        ]:
            self.assertEqual(infer_tip(root, *wh), tip)
            def offsets(scale):
                return {o["selection"]["indices"][0]: o["delta"] for o in
                        tail_operations([v*scale for v in wh], 0, root, tip, 2, 2, .14, 1)}
            result = offsets(1)
            self.assertEqual(result, offsets(3))
            self.assertNotIn(fixed_index, result)
            self.assertGreater(abs(result[tip_index][axis]), .1)
            self.assertEqual(result[tip_index][1-axis], 0)

    def test_explicit_tip_can_override_the_long_dimension(self):
        wh, root, tip = (180, 60), [.5, 1], [.5, 0]
        self.assertNotEqual(infer_tip(root, *wh), tip)
        ops = tail_operations(wh, 0, root, tip, 2, 2, .14, 1)
        self.assertTrue(ops)
        self.assertTrue(all(o["delta"][0] < 0 and o["delta"][1] == 0 for o in ops))
        self.assertNotIn(7, [o["selection"]["indices"][0] for o in ops])
