import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import discovery as d

SHORTCUTS = """<shortcuts>
  <shortcut name="record_toggle" shortcut_type="int" state_type="int">
    <!-- Toggles recording on/off. -->
  </shortcut>
  <shortcut name="macro_is_listening" undocumented="true">
    <shortcut_dictionary>
      <entry key="gesture" type="string" />
      <entry key="is_listening" type="bool" />
    </shortcut_dictionary>
  </shortcut>
  <shortcut name="media_delegate">
    <shortcut name="media_delegate_add_selection" shortcut_type="string" />
  </shortcut>
  <shortcut name="launch_exe" undocumented="true">
    <shortcut_dictionary><entry key="file_path" type="string" /><entry key="command_line" type="string" /></shortcut_dictionary>
  </shortcut>
  <shortcut name="launch_and_log_exe" undocumented="true" />
  <shortcut name="delete_global_var" />
  <shortcut name="old_thing" deprecated="true" />
  <shortcut name="secret" internal_only="true" />
  <group>
    <prefix name="ddr1" />
    <prefix name="ddr2" undocumented="true" />
    <suffix name="_play" shortcut_type="void" state_type="bool">
      <!-- Play the target media bin. -->
    </suffix>
    <suffix name="_stop" />
  </group>
</shortcuts>"""

VERSION = """<product_information>
  <product_model>TCMINIS_SUB_SW</product_model>
  <product_name>TriCaster Mini S</product_name>
  <product_version>8-6</product_version>
</product_information>"""

SWITCHER = """<switcher_update>
  <switcher_overlays>
    <overlay z_order_position="0" source="DDR1"/><overlay z_order_position="1" source="DDR2"/>
    <overlay z_order_position="2" source=""/>
  </switcher_overlays>
  <inputs>
    <physical_input physical_input_number="Input10"/>
    <physical_input physical_input_number="Input2"/>
    <physical_input physical_input_number="BFR1"/>
    <physical_input physical_input_number="DDR1_A"/>
    <simulated_input simulated_input_number="DDR2"/>
    <simulated_input simulated_input_number="DDR1"/>
    <simulated_input simulated_input_number="GFX1"/>
    <simulated_input simulated_input_number="V1"/>
    <simulated_input simulated_input_number="preview"/>
  </inputs>
</switcher_update>"""


class ShortcutsConfig(unittest.TestCase):
    def setUp(self):
        self.sc = d.parse_shortcuts_config(SHORTCUTS)

    def test_standalone_and_group_expansion(self):
        self.assertEqual(
            set(self.sc),
            {"record_toggle", "macro_is_listening", "ddr1_play", "ddr1_stop", "ddr2_play", "ddr2_stop",
         "media_delegate", "media_delegate_add_selection", "launch_exe", "launch_and_log_exe",
         "delete_global_var", "old_thing", "secret"},
        )

    def test_types_and_description_from_comment(self):
        rec = self.sc["record_toggle"]
        self.assertEqual((rec.shortcut_type, rec.state_type), ("int", "int"))
        self.assertEqual(rec.description, "Toggles recording on/off.")
        self.assertEqual(self.sc["ddr1_play"].description, "Play the target media bin.")

    def test_arguments(self):
        self.assertEqual(
            self.sc["macro_is_listening"].arguments, {"gesture": "string", "is_listening": "bool"}
        )

    def test_undocumented_inherited_from_prefix_or_definition(self):
        self.assertTrue(self.sc["macro_is_listening"].undocumented)
        self.assertTrue(self.sc["ddr2_play"].undocumented)  # via prefix
        self.assertFalse(self.sc["ddr1_play"].undocumented)

    def test_nested_shortcut_is_parsed(self):
        self.assertEqual(self.sc["media_delegate_add_selection"].shortcut_type, "string")

    def test_classify_blocks_launchers_even_if_the_name_is_unlisted(self):
        self.assertEqual(d.classify("launch_exe", self.sc["launch_exe"])[0], "blocked")
        self.assertEqual(d.classify("launch_and_log_exe", self.sc["launch_and_log_exe"])[0], "blocked")
        self.assertEqual(d.classify("launch_something_new", None)[0], "blocked")

    def test_classify_blocks_anything_taking_a_command_line(self):
        sc = d.Shortcut("run_it", arguments={"command_line": "string"})
        self.assertEqual(d.classify("run_it", sc)[0], "blocked")

    def test_classify_asks_for_confirmation(self):
        for name in ("delete_global_var", "old_thing", "secret", "macro_is_listening"):
            level, why = d.classify(name, self.sc[name])
            self.assertEqual(level, "confirm", name)
            self.assertTrue(why)
        self.assertEqual(d.classify("main_delete_compbin", None)[0], "confirm")

    def test_classify_asks_for_confirmation_before_resetting_ai_calibration(self):
        self.assertEqual(d.classify("v2_c_ai_reset_calibration", None)[0], "confirm")
        self.assertEqual(d.classify("v2_c_ai_start_calibration", None)[0], "ok")

    def test_classify_lets_ordinary_shortcuts_through(self):
        self.assertEqual(d.classify("ddr1_play", self.sc["ddr1_play"]), ("ok", ""))
        self.assertEqual(d.classify("record_toggle", self.sc["record_toggle"]), ("ok", ""))
        self.assertEqual(d.classify("undeletable_thing", None)[0], "ok")  # whole-word match only

    def test_suggest(self):
        self.assertIn("ddr1_play", d.suggest("ddr1_plya", self.sc))
        self.assertEqual(d.suggest("zzzzzz", self.sc), [])


class VersionAndSwitcher(unittest.TestCase):
    def test_version(self):
        v = d.parse_version(VERSION)
        self.assertEqual(v["product_model"], "TCMINIS_SUB_SW")
        self.assertEqual(v["product_version"], "8-6")

    def test_switcher_inventory_is_naturally_sorted(self):
        sw = d.parse_switcher(SWITCHER)
        self.assertEqual(sw["inputs"], ["Input2", "Input10"])
        self.assertEqual(sw["buffers"], ["BFR1"])
        self.assertEqual(sw["ddrs"], ["DDR1", "DDR2"])  # DDR1_A is a physical feed, not a DDR
        self.assertEqual(sw["gfx"], ["GFX1"])
        self.assertEqual(sw["virtual_inputs"], ["V1"])
        self.assertEqual(sw["overlay_slots"], 3)
        self.assertEqual(sw["dsk_layers"], 2)  # the trailing empty slot is a placeholder, not a DSK


if __name__ == "__main__":
    unittest.main()
