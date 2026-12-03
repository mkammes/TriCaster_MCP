import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import units as u


class Spec(unittest.TestCase):
    def test_parse_spec(self):
        self.assertEqual(u.parse_spec("10.0.0.5"), ("10.0.0.5", 80))
        self.assertEqual(u.parse_spec(" 10.0.0.5:8080 "), ("10.0.0.5", 8080))
        with self.assertRaises(ValueError):
            u.parse_spec("  ")


class RegistryConfig(unittest.TestCase):
    def test_no_config_means_no_target_and_no_hardcoded_default(self):
        r = u.Registry(environ={}, state_file=None)
        with self.assertRaisesRegex(u.NoUnitError, "No TriCaster is configured"):
            r.target()

    def test_single_host_env_is_selected_automatically(self):
        r = u.Registry(environ={"TRICASTER_HOST": "10.0.0.5", "TRICASTER_PORT": "8080"}, state_file=None)
        self.assertEqual(r.target(), ("10.0.0.5", 8080))

    def test_several_units_require_an_explicit_choice(self):
        r = u.Registry(environ={"TRICASTER_UNITS": "mini=10.0.0.1,tc2=10.0.0.2"}, state_file=None)
        with self.assertRaisesRegex(u.NoUnitError, "none is selected"):
            r.target()
        r.select("tc2")
        self.assertEqual(r.target(), ("10.0.0.2", 80))

    def test_default_env_picks_the_unit(self):
        r = u.Registry(environ={"TRICASTER_UNITS": "mini=10.0.0.1,tc2=10.0.0.2", "TRICASTER_DEFAULT": "mini"}, state_file=None)
        self.assertEqual(r.target(), ("10.0.0.1", 80))

    def test_bad_units_entry(self):
        with self.assertRaisesRegex(ValueError, "name=host"):
            u.Registry(environ={"TRICASTER_UNITS": "10.0.0.1"}, state_file=None)


class RegistryState(unittest.TestCase):
    def test_selection_and_found_units_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "state.json"
            r = u.Registry(environ={}, state_file=f)
            r.add("Studio A", "10.0.0.5")
            r.add("Studio B", "10.0.0.6", 8080)
            r.select("studio-b")
            again = u.Registry(environ={}, state_file=f)
            self.assertEqual(again.units["studio-a"], ("10.0.0.5", 80))
            self.assertEqual(again.target(), ("10.0.0.6", 8080))

    def test_env_units_are_not_written_to_the_state_file(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "state.json"
            r = u.Registry(environ={"TRICASTER_HOST": "10.0.0.5"}, state_file=f)
            r.save()
            self.assertEqual(json.loads(f.read_text())["units"], {})

    def test_corrupt_state_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "state.json"
            f.write_text("{not json")
            self.assertEqual(u.Registry(environ={}, state_file=f).units, {})

    def test_add_dedupes_names_but_not_the_same_address(self):
        r = u.Registry(environ={}, state_file=None)
        self.assertEqual(r.add("TC", "10.0.0.1"), "tc")
        self.assertEqual(r.add("TC", "10.0.0.1"), "tc")      # same unit again
        self.assertEqual(r.add("TC", "10.0.0.2"), "tc-2")    # different unit, same label

    def test_resolve_by_name_or_address(self):
        r = u.Registry(environ={}, state_file=None)
        r.add("mini", "10.0.0.1")
        self.assertEqual(r.resolve("mini"), ("mini", "10.0.0.1", 80))
        self.assertEqual(r.resolve("10.0.0.1"), ("mini", "10.0.0.1", 80))
        self.assertEqual(r.resolve("10.0.0.9:81"), (None, "10.0.0.9", 81))


class Scanning(unittest.TestCase):
    def test_scan_keeps_answers_and_sorts_numerically(self):
        hosts = ["10.0.0.100", "10.0.0.9", "10.0.0.50"]
        got = u.scan(hosts, lambda h: {"host": h} if h != "10.0.0.50" else None)
        self.assertEqual([g["host"] for g in got], ["10.0.0.9", "10.0.0.100"])

    def test_hosts_in_refuses_huge_ranges(self):
        import ipaddress
        self.assertEqual(len(u.hosts_in([ipaddress.ip_network("10.0.0.0/24")])), 254)
        with self.assertRaisesRegex(ValueError, "Refusing to scan"):
            u.hosts_in([ipaddress.ip_network("10.0.0.0/16")])


if __name__ == "__main__":
    unittest.main()
