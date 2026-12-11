import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class HostDependencyTests(unittest.TestCase):
    def module(self):
        self.assertTrue((ROOT / "hostdeps.py").is_file())
        spec = importlib.util.spec_from_file_location("hostdeps", ROOT / "hostdeps.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_host_package_identity_requires_exact_version_and_amd64(self):
        h = self.module()
        fields = {"Package": "libtalloc2", "Version": "2.4.2-1build2", "Architecture": "amd64"}
        self.assertTrue(h.matches_deb(fields, "libtalloc2", "2.4.2-1build2"))
        self.assertFalse(h.matches_deb(dict(fields, Architecture="armhf"), "libtalloc2", "2.4.2-1build2"))
        self.assertFalse(h.matches_deb(fields, "libtalloc2", "different"))
        self.assertFalse(h.matches_deb(fields, "libtalloc-dev", "2.4.2-1build2"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
