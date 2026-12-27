"""Regression cases for production decisions, controlled playback and material audits."""
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image
from psd_tools import PSDImage

from live_reference import solve
from live_replay import compare, dense_motion, read, settings, summarize
from live_rules import library, plan, search
from rig_lab.attach import attach
from semantic_audit import audit, gate, template
from stress_motion import motion

EXAMPLES = Path(__file__).resolve().parent / "examples/live"


class Materials(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name)
        self.spec = read(EXAMPLES/"manifest.json")
        y,x = np.mgrid[:100,:100]
        self.base = np.zeros((100,100,4),np.uint8)
        self.base[(x-50)**2+(y-45)**2<35**2] = [220,210,195,255]
        self.tip = np.zeros_like(self.base)
        self.tip[((x-50)/10)**2+((y-52)/35)**2<1] = [235,225,215,255]

    def result(self):
        Image.fromarray(self.base).save(self.path/"hair_base.png")
        Image.fromarray(self.tip).save(self.path/"strand.png")
        return audit(self.spec,parts=self.path)

    def test_isolated_seam_moves_on_solid_backing(self):
        report = self.result()
        self.assertTrue(report["passed"], report)
        self.assertGreater(report["overlap"]["contacts"][0]["probes"][0]["exposed_px"],0)
        self.base[40:46,45:49]=0
        report = self.result()
        self.assertFalse(report["passed"])
        self.assertIn("backing_hole", report["overlap"]["alerts"][0]["errors"])
        self.assertFalse(report["failed"])  # correct anchors alone missed the gap

    def test_duplicate_contour_root_and_break(self):
        self.tip[59:63]=0
        row = self.spec["layers"][1]
        row["owns"]=["temple_outline"]
        row["links"][0]["point"]="ear"
        errors = self.result()["layers"][1]["errors"]
        self.assertIn("broken_continuation",errors)
        self.assertTrue(any("duplicate_contour" in e for e in errors))
        self.assertTrue(any("detached_attach" in e for e in errors))
        self.tip[75:]=0
        self.assertIn("missing_anchor:tip",self.result()["layers"][1]["errors"])

    def test_static_coverage_cannot_clear_relative_motion(self):
        self.spec["pairs"] = []
        r = self.result()
        self.assertIn("missing_motion_test",r["overlap"]["alerts"][0]["errors"])

    def test_partial_repaint_renew_review_after_edit(self):
        self.base[32:59,49:52] = self.tip[32:59,49:52] = [42,27,35,255]
        alert = self.result()["overlap"]["alerts"][0]
        self.assertIn("coincident_detail",alert["review"])
        self.spec["pairs"][0]["review"] = dict(basis="test deliberately co-painted accent",evidence=alert["evidence"])
        self.assertTrue(self.result()["passed"])
        self.base[55,51,0] += 1
        self.assertFalse(self.result()["passed"])

    def test_forbidden_or_duplicate_hidden_material(self):
        pair = self.spec["pairs"][0]
        pair.update(relation="separate",area_px=[0,1])
        self.assertIn("forbidden_overlap",self.result()["overlap"]["alerts"][0]["errors"])
        self.tip = self.base.copy()
        self.assertIn("duplicated_material",self.result()["overlap"]["alerts"][0]["errors"])

    def test_psd_inventory_and_actual_binding_gate(self):
        from live_workflow import main
        psd = PSDImage.new("RGBA",(100,100))
        psd.create_pixel_layer(Image.fromarray(self.base),name="hair_base")
        psd.create_pixel_layer(Image.fromarray(self.tip),name="strand")
        doc = self.path/"a.psd"
        psd.save(doc)
        config = self.path/"check.json"
        self.spec["pairs"][0]["require_psd_order"]=True
        config.write_text(json.dumps(self.spec))
        gate(config,doc,self.path/"ok")
        cmd = ["bind",str(config),"--psd",str(doc),"--out"]
        with patch("autorig.editor_path"), patch("autorig.run_pipeline") as build:
            main(cmd+[str(self.path/"bound")])
            build.assert_called_once()
        layer = psd.create_pixel_layer(Image.fromarray(self.tip),name="old_drawing")
        layer.visible=False
        psd.save(doc)
        self.assertTrue(template(doc)["layers"][-1]["hidden"])
        with self.assertRaisesRegex(ValueError,"stopped binding"):
            gate(config,doc,self.path/"bad")
        self.assertIn("psd:extra_or_duplicate:old_drawing:1",read(self.path/"bad/semantic-audit.json")["inventory"])
        with patch("autorig.editor_path"), patch("autorig.run_pipeline") as build, patch("sys.stderr"):
            with self.assertRaises(SystemExit):
                main(cmd+[str(self.path/"blocked")])
            build.assert_not_called()
            self.assertTrue((self.path/"blocked/qa_gate/semantic-audit.json").exists())


class Production(unittest.TestCase):
    def test_study_retains_counterexamples(self):
        rules = library()
        self.assertEqual(len(rules),57)
        self.assertEqual(sum(len(x["trials"]) for x in rules),64)
        self.assertEqual(sum(len(x["related"]) for x in rules),231)
        self.assertEqual(len(search(verdict="反例")),12)
        self.assertEqual(search("#57")[0]["id"],57)
        self.assertEqual(search("错误重叠")[0]["id"],102)
        self.assertIn(10,[r["id"] for r in search("远眼")[:4]])
        self.assertEqual(len(plan(read(EXAMPLES/"plan.json"))["trials"]),2)

    def test_tapered_attachment_keeps_tip_and_rejects_fold(self):
        spec = read(EXAMPLES/"attach.json")
        p = spec["poses"][0]
        r = attach(spec)
        self.assertTrue(r["passed"])
        self.assertEqual(r["poses"][0]["vertices"][2:],p["child"][2:])
        self.assertEqual(r["poses"][0]["correction"][1],0)
        p["child"][2][1]=-1
        self.assertFalse(attach(spec)["passed"])

    def test_nonuniform_time_does_not_become_uniform_turn(self):
        times = np.array([0.,.02,.10,.13,.20])
        points = np.zeros((5,2,2))
        points[:,0,0] = [0,1,5,12,0]
        points[:,:,0] += np.arange(5)[:,None]
        spec = dict(ranges={"X":[0,5]},stabilizers=[1],smoothing_frames=0,anchors=[
            dict(frame=i,points=points[i].tolist(),values={"X":x}) for i,x in [(0,0),(2,5),(4,0)]])
        err = np.zeros((5,2))
        err[1,1] = 9
        with patch("live_reference.track",return_value=(times,24,True,points,err,err<0)):
            r = solve(Path(__file__),spec)
        self.assertEqual(r["rows"][6]["X"],5)
        self.assertEqual(r["review_by_point"],[0,1])
        self.assertEqual(r["clipped_frames"],[3])
        self.assertEqual(dense_motion(motion(r["rows"])),r["rows"])

    def test_lost_points_follow_the_selected_video_clock(self):
        spec = dict(ranges={"X":[0,10]}, smoothing_frames=0, anchors=[
            dict(frame=i, points=[[x,50]], values={"X":v})
            for i,x,v in [(0,20,0),(2,80,10),(4,20,0)]])
        # Blank frames force real optical flow to fail. A late invalid stamp
        # must switch even the first interval back to the nominal frame rate.
        for last, clock, expected in [(200,"pts",32), (180,"fps",50)]:
            with self.subTest(clock=clock), patch("live_reference.cv.VideoCapture") as capture:
                reader = capture.return_value
                reader.get.side_effect = [30, 0, 20, 100, 180, last]
                reader.read.return_value = (True, np.zeros((100,120,3), np.uint8))
                reader.grab.return_value = False
                r = solve(Path(__file__), spec)
                self.assertEqual(r["timebase"], clock)
                self.assertTrue(r["lost"][1][0])
                self.assertEqual([row[0][0] for row in r["feature_xy"]], [20,expected,80,expected,20])
                self.assertEqual(r["source_inputs"][2]["X"], 10)

    def test_native_pair_and_comparison_integrity(self):
        cfg = settings({"watch":{"tip":{}},"layer_pairs":[dict(top="a",base="b",mode="exclusive")]})
        value = dict(visible=True,alpha=0,drift=0,effect=0,step=0,accel=0)
        f = dict(flips=[],bad=[],layers=[[1,1,1]],watch={"tip":value})
        result = summarize([f]*122,cfg,2)
        self.assertFalse(result["passed"])
        self.assertEqual(result["layer_pairs"][0]["before_hold"],2)
        with self.assertRaisesRegex(ValueError,"differs"):
            compare({"controls":cfg},{"controls":dict(cfg,count=45)})


if __name__ == "__main__":
    unittest.main()
