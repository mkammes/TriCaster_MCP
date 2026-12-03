import sys
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import discovery as d
import server
import units

SHORTCUTS = """<shortcuts>
  <shortcut name="main_background_take" shortcut_type="void" state_type="bool"/>
  <shortcut name="record_toggle" shortcut_type="int" state_type="int"/>
  <shortcut name="main_background_select_index" shortcut_type="int"/>
  <shortcut name="main_background_select_fade" shortcut_type="void" state_type="bool"/>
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


EFFECTS = """<switcher_ui_effects><switcher name="main"><effect_bin>
  <effect1 effect="cut" /><effect2 effect="fade" />
  <effect3 effect="C:\\ProgramData\\NewTek\\Effects\\Transitions\\Fades\\Additive Fade.trans" />
  <effect4 effect="C:\\ProgramData\\NewTek\\Effects\\Transitions\\Fades\\Non Additive Fade.trans" />
  <effect5 effect="C:\\ProgramData\\NewTek\\Effects\\Transitions\\Fades\\Flash.trans" />
  <effect6 effect="C:\\ProgramData\\NewTek\\Effects\\Transitions\\Fades\\Clouds.trans" />
</effect_bin></switcher></switcher_ui_effects>"""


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
            if u.path == "/v1/dictionary" and q.get("key") == "switcher_ui_effects":
                return EFFECTS
            raise AssertionError(f"unexpected request {path}")

        server._get = fake_get
        self._orig_registry = server.registry
        server.registry = units.Registry(environ={"TRICASTER_HOST": "test"}, state_file=None)
        server._caps_cache.clear()
        server._caps_cache[("test", 80)] = {"t": time.monotonic(), "data": {
                "host": "test",
                "unit": "default",
                "errors": [],
                "product": {"product_name": "Test", "product_version": "8-6"},
                "switcher": d.parse_switcher(switcher_xml()),
                "shortcuts": d.parse_shortcuts_config(SHORTCUTS),
        }}

    def tearDown(self):
        server._get = self._orig_get
        server.registry = self._orig_registry
        server._caps_cache.clear()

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

    # -- transition effects ------------------------------------------------------------
    def test_effect_selected_by_name_uses_one_based_file_effect_index(self):
        # observed on a real unit: select_index counts file effects only, from 1
        server._handle("set_transition_effect", {"effect": "flash"})
        self.assertEqual(self.sent, [("main_background_select_index", {"value": "3"})])

    def test_effect_selected_by_full_path_and_extension(self):
        server._handle("set_transition_effect", {"effect": "Clouds.trans"})
        self.assertEqual(self.sent[-1], ("main_background_select_index", {"value": "4"}))

    def test_effect_ambiguous_and_missing(self):
        with self.assertRaisesRegex(ValueError, "several effects"):
            server._handle("set_transition_effect", {"effect": "additive"})   # Additive + Non Additive
        with self.assertRaisesRegex(ValueError, "Available: cut, fade, Additive Fade"):
            server._handle("set_transition_effect", {"effect": "wipe"})
        self.assertEqual(self.sent, [])

    def test_list_transition_effects(self):
        out = server._handle("list_transition_effects", {})
        self.assertIn("3. Flash", out)

    # -- recorders ---------------------------------------------------------------------
    def test_recorder_one_uses_record_toggle(self):
        server._handle("start_record", {})
        self.assertEqual(self.sent, [("record_toggle", {"value": "1"})])

    def test_recorder_two_is_refused_with_an_explanation(self):
        with self.assertRaisesRegex(ValueError, "one record control"):
            server._handle("start_record", {"recorder": 2})
        with self.assertRaisesRegex(ValueError, "one record control"):
            server._handle("get_record_state", {"recorder": 2})
        self.assertEqual(self.sent, [])

    # -- choosing a unit ---------------------------------------------------------------
    def test_use_tricaster_switches_only_after_the_unit_answers(self):
        info = {"host": "10.0.0.9", "port": 80, "product_name": "TriCaster Mini S",
                "product_version": "8-6", "machine_name": "STUDIO-A", "session_name": "Show"}
        orig = server._probe
        try:
            server._probe = lambda host, port=80, timeout=1.5: info if host == "10.0.0.9" else None
            out = server._handle("use_tricaster", {"unit": "10.0.0.9"})
            self.assertIn("Selected 'studio-a'", out)
            self.assertEqual(server.registry.target(), ("10.0.0.9", 80))
            with self.assertRaisesRegex(ValueError, "Selection unchanged"):
                server._handle("use_tricaster", {"unit": "10.0.0.77"})
            self.assertEqual(server.registry.target(), ("10.0.0.9", 80))  # still the last good one
        finally:
            server._probe = orig

    def test_find_tricasters_registers_what_answers(self):
        found = {"10.0.0.2": {"host": "10.0.0.2", "port": 80, "product_name": "TriCaster 2 Elite",
                              "product_version": "8-5", "machine_name": "TC2", "session_name": "Live"}}
        orig = server._probe
        try:
            server._probe = lambda host, port=80, timeout=1.5: found.get(host)
            out = server._handle("find_tricasters", {"subnet": "10.0.0.0/29"})
            self.assertIn("1 TriCaster(s) found", out)
            self.assertIn("tc2", server.registry.units)
        finally:
            server._probe = orig

    def test_no_unit_selected_sends_nothing(self):
        server.registry = units.Registry(environ={}, state_file=None)
        with self.assertRaisesRegex(ValueError, "No TriCaster is configured"):
            server._handle("cut_transition", {})
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
