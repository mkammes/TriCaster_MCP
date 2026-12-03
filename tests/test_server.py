import sys
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import discovery as d
import server

SHORTCUTS = """<shortcuts>
  <shortcut name="main_background_take" shortcut_type="void" state_type="bool"/>
  <shortcut name="record_toggle" shortcut_type="int" state_type="int"/>
  <shortcut name="framebuffer_flowics_scene"><shortcut_dictionary>
    <entry key="index" type="int"/><entry key="scene" type="string"/><entry key="scene_id" type="string"/>
  </shortcut_dictionary></shortcut>
  <shortcut name="framebuffer_flowics_set_text"><shortcut_dictionary>
    <entry key="index" type="int"/><entry key="overlay" type="string"/><entry key="overlay_id" type="string"/>
    <entry key="control" type="string"/><entry key="value" type="string"/>
  </shortcut_dictionary></shortcut>
  <group>
    <prefix name="main_dsk1"/><prefix name="main_dsk2"/>
    <suffix name="_take"/><suffix name="_position_z" shortcut_type="double"/>
    <suffix name="_position_z_delta_value" shortcut_type="double"/>
    <suffix name="_apply_zoom_to_comp" shortcut_type="bool"/>
  </group>
  <group><prefix name="ddr1"/><prefix name="ddr2"/><suffix name="_play"/></group>
</shortcuts>"""


def switcher_xml(dsk1_tbar="0"):
    return f"""<switcher_update>
  <switcher_overlays>
    <overlay z_order_position="0"><tbar position="{dsk1_tbar}"/></overlay>
    <overlay z_order_position="1"><tbar position="0"/></overlay>
  </switcher_overlays>
  <inputs><simulated_input simulated_input_number="DDR1"/><simulated_input simulated_input_number="DDR2"/></inputs>
</switcher_update>"""


class ServerTools(unittest.TestCase):
    def setUp(self):
        self.sent: list[tuple[str, dict]] = []
        self.dsk1_tbar = "0"
        self._orig_get = server._get

        def fake_get(path, timeout=server.TIMEOUT):
            u = urlparse(path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/v1/shortcut":
                self.sent.append((q.pop("name"), q))
                return "Shortcut executed"
            if u.path == "/v1/dictionary" and q.get("key") == "switcher":
                return switcher_xml(self.dsk1_tbar)
            raise AssertionError(f"unexpected request {path}")

        server._get = fake_get
        server._caps_cache.update(
            t=time.monotonic(),
            data={
                "host": "test",
                "errors": [],
                "product": {"product_name": "Test", "product_version": "8-6"},
                "switcher": d.parse_switcher(switcher_xml()),
                "shortcuts": d.parse_shortcuts_config(SHORTCUTS),
            },
        )

    def tearDown(self):
        server._get = self._orig_get
        server._caps_cache.update(t=0.0, data=None)

    def test_cut_uses_a_shortcut_that_exists(self):
        server._handle("cut_transition", {})
        self.assertEqual(self.sent, [("main_background_take", {})])

    def test_unknown_shortcut_is_not_sent(self):
        with self.assertRaisesRegex(ValueError, "Did you mean.*main_background_take"):
            server._handle("send_shortcut", {"name": "main_background_cut"})
        self.assertEqual(self.sent, [])

    def test_force_sends_unknown_shortcut(self):
        server._handle("send_shortcut", {"name": "totally_new", "force": True})
        self.assertEqual(self.sent, [("totally_new", {})])

    def test_dsk_on_takes_only_when_off(self):
        self.assertIn("brought on", server._handle("dsk_on", {"dsk": 1}))
        self.assertEqual(self.sent, [("main_dsk1_take", {})])

    def test_dsk_on_is_noop_when_already_on(self):
        self.dsk1_tbar = "1"
        self.assertIn("already on", server._handle("dsk_on", {"dsk": 1}))
        self.assertEqual(self.sent, [])

    def test_dsk_off_takes_when_on(self):
        self.dsk1_tbar = "1"
        server._handle("dsk_off", {"dsk": 1})
        self.assertEqual(self.sent, [("main_dsk1_take", {})])

    def test_dsk_mid_transition_refuses(self):
        self.dsk1_tbar = "0.4"
        with self.assertRaisesRegex(ValueError, "mid-transition"):
            server._handle("dsk_on", {"dsk": 1})
        self.assertEqual(self.sent, [])

    def test_dsk_out_of_range(self):
        with self.assertRaisesRegex(ValueError, "2 DSK layers"):
            server._handle("dsk_on", {"dsk": 3})

    def test_ddr_out_of_range(self):
        with self.assertRaisesRegex(ValueError, "DDR9 does not exist"):
            server._handle("ddr_play", {"ddr": 9})
        self.assertEqual(self.sent, [])

    def test_flowics_set_text_serialises_value_and_arguments(self):
        server._handle("flowics_set_text", {"index": 2, "overlay": "Lower third", "control": "Name", "value": "Ada"})
        (name, q), = self.sent
        self.assertEqual(name, "framebuffer_flowics_set_text")
        self.assertEqual(q, {"value": "Ada", "index": "2", "control": "Name", "overlay": "Lower third"})

    def test_flowics_needs_exactly_one_of_name_or_id(self):
        with self.assertRaisesRegex(ValueError, "exactly one"):
            server._handle("flowics_set_scene", {"index": 1})
        with self.assertRaisesRegex(ValueError, "exactly one"):
            server._handle("flowics_set_scene", {"index": 1, "scene": "a", "scene_id": "b"})
        self.assertEqual(self.sent, [])

    def test_undeclared_argument_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "does not take bogus"):
            server._handle("send_shortcut", {"name": "framebuffer_flowics_scene", "params": {"bogus": 1}})

    def test_params_cannot_shadow_name_or_value(self):
        with self.assertRaisesRegex(ValueError, "cannot contain"):
            server._handle("send_shortcut", {"name": "record_toggle", "params": {"name": "x"}})

    def test_layer_z_absolute_and_relative(self):
        server._handle("set_layer_z", {"target": "main_dsk1", "value": 0.5})
        server._handle("set_layer_z", {"target": "main_dsk2", "value": -0.1, "relative": True})
        self.assertEqual(self.sent, [("main_dsk1_position_z", {"value": "0.5"}),
                                     ("main_dsk2_position_z_delta_value", {"value": "-0.1"})])

    def test_layer_z_bad_target(self):
        with self.assertRaisesRegex(ValueError, "not a shortcut"):
            server._handle("set_layer_z", {"target": "main_dsk9", "value": 1})

    def test_apply_to_comp(self):
        server._handle("apply_layer_to_comp", {"target": "main_dsk1", "aspect": "zoom", "enabled": False})
        self.assertEqual(self.sent, [("main_dsk1_apply_zoom_to_comp", {"value": "false"})])


if __name__ == "__main__":
    unittest.main()
