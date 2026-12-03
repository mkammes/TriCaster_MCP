import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import units as u


class Spec(unittest.TestCase):
    def test_parse_spec_edge_cases(self):
        self.assertEqual(u.parse_spec("[::1]:8080"), ("::1", 8080))
        self.assertEqual(u.parse_spec("fe80::1"), ("fe80::1", 80))          # bare IPv6: no port
        self.assertEqual(u.parse_spec("studio.local:81"), ("studio.local", 81))
        for bad in ("host:99999", "host:0", "host:abc", "http://host", "host/path", "a b", "[::1", ":80"):
            with self.assertRaises(ValueError, msg=bad):
                u.parse_spec(bad)

    def test_private_hosts_only(self):
        for ok in ("10.0.0.1", "192.168.1.5", "127.0.0.1", "169.254.1.1", "::1"):
            self.assertTrue(u.is_private_host(ok), ok)
        for bad in ("8.8.8.8", "1.1.1.1", "93.184.216.34"):
            self.assertFalse(u.is_private_host(bad), bad)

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

    def test_bad_config_is_reported_not_raised(self):
        r = u.Registry(environ={"TRICASTER_UNITS": "10.0.0.1"}, state_file=None)
        with self.assertRaisesRegex(u.NoUnitError, "name=host"):
            r.target()
        r = u.Registry(environ={"TRICASTER_HOST": "10.0.0.1", "TRICASTER_PORT": "abc"}, state_file=None)
        self.assertIn("TRICASTER_PORT", r.config_error)

    def test_unknown_default_is_not_silently_replaced_by_a_saved_selection(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.json"
            f.write_text(json.dumps({"units": {"tc2": "10.0.0.2"}, "active": "tc2"}))
            r = u.Registry(environ={"TRICASTER_DEFAULT": "tc-2"}, state_file=f)  # typo
            self.assertIsNone(r.active)
            with self.assertRaisesRegex(u.NoUnitError, "TRICASTER_DEFAULT='tc-2' is not a known unit"):
                r.target()

    def test_precedence_is_documented_behaviour(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.json"
            f.write_text(json.dumps({"units": {"other": "10.0.0.9"}, "active": "other"}))
            # exactly one unit named in the environment wins over a remembered selection
            self.assertEqual(u.Registry(environ={"TRICASTER_HOST": "10.0.0.5"}, state_file=f).target(), ("10.0.0.5", 80))
            # several named units: the remembered selection is honoured
            r = u.Registry(environ={"TRICASTER_UNITS": "a=10.0.0.1,b=10.0.0.2"}, state_file=f)
            self.assertEqual(r.active, "other")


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


class Hardening(unittest.TestCase):
    def test_malformed_state_files_never_crash_startup(self):
        shapes = ['[]', '{"units": []}', '{"units": null}', '{"units": {"a": ""}}', '{"units": {"a": 5}}',
                  '{"active": ["x"]}', '{"identity": []}', '"just a string"', '{"units": {"a": "http://x"}}']
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.json"
            for text in shapes:
                f.write_text(text)
                r = u.Registry(environ={}, state_file=f)
                self.assertEqual(r.units, {}, text)

    def test_save_is_atomic_and_leaves_no_temp_files(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.json"
            r = u.Registry(environ={}, state_file=f)
            r.add("a", "10.0.0.1")
            r.select("a")
            self.assertEqual(json.loads(f.read_text())["active"], "a")
            self.assertEqual([p.name for p in Path(d).iterdir()], ["s.json"])

    def test_a_device_cannot_shadow_another_by_naming_itself_after_its_address(self):
        r = u.Registry(environ={}, state_file=None)
        r.add("tc2", "10.10.13.113")
        rogue = r.add("10.10.13.113", "10.10.13.99")        # rogue reports machine_name = the real address
        self.assertNotEqual(rogue, "10.10.13.113")
        self.assertEqual(r.resolve("10.10.13.113")[1:], ("10.10.13.113", 80))   # still the real box

    def test_names_are_length_capped(self):
        self.assertLessEqual(len(u.sanitize_name("A" * 5000)), 40)

    def test_identity_is_recorded_then_enforced(self):
        r = u.Registry(environ={}, state_file=None)
        r.add("mini", "10.0.0.1")
        r.check_identity("mini", "STUDIO-A")                 # first sight: recorded
        r.check_identity("mini", "STUDIO-A")                 # same box: fine
        with self.assertRaisesRegex(ValueError, "now answers as 'STUDIO-B'"):
            r.check_identity("mini", "STUDIO-B")             # address reassigned
        r.set_identity("mini", "STUDIO-B")                   # explicit re-selection re-baselines
        r.check_identity("mini", "STUDIO-B")

    def test_identity_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.json"
            r = u.Registry(environ={}, state_file=f)
            r.add("mini", "10.0.0.1"); r.select("mini"); r.check_identity("mini", "STUDIO-A")
            again = u.Registry(environ={}, state_file=f)
            with self.assertRaises(ValueError):
                again.check_identity("mini", "OTHER")


class Scanning(unittest.TestCase):
    def test_scan_survives_an_ipv6_result(self):
        got = u.scan(["::1", "10.0.0.2"], lambda h: {"host": h})
        self.assertEqual({g["host"] for g in got}, {"::1", "10.0.0.2"})

    def test_public_ranges_are_refused(self):
        import ipaddress
        with self.assertRaisesRegex(ValueError, "only private networks"):
            u.hosts_in([ipaddress.ip_network("8.8.8.0/24")])

    def test_automatic_scan_skips_what_does_not_fit_instead_of_failing(self):
        import ipaddress
        nets = [ipaddress.ip_network(f"10.{i}.0.0/22") for i in range(3)]   # 3 x 1024 > budget
        hosts, skipped = u.budgeted_hosts(nets)
        self.assertEqual(len(skipped), 2)
        self.assertTrue(0 < len(hosts) <= u.MAX_HOSTS)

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
