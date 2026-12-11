"""Exercise the pinned fake-hwclock shell with a fake date command, never the host clock."""
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from target import yuri

DATE = r'''#!/usr/bin/python3
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
p=Path(os.environ['FAKE_NOW_FILE'])
args=sys.argv[1:]
parse=lambda s: int(datetime.strptime(s,'%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc).timestamp())
if '-d' in args:
    print(parse(args[args.index('-d')+1]))
elif '-s' in args:
    p.write_text(str(parse(args[args.index('-s')+1])))
elif '+%s' in args:
    print(p.read_text())
else:
    print(datetime.fromtimestamp(int(p.read_text()),timezone.utc).strftime('%Y-%m-%d %H:%M:%S'))
'''


@unittest.skipUnless(os.environ.get("YURI_BASE_ROOTFS"), "set YURI_BASE_ROOTFS to the pinned ARM rootfs")
class ExistingClockTests(unittest.TestCase):
    def test_first_boot_future_clock_and_saved_time(self):
        script = Path(os.environ["YURI_BASE_ROOTFS"]) / "sbin/fake-hwclock"
        self.assertTrue(script.is_file())
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            date = directory / "date"
            date.write_text(DATE)
            date.chmod(0o755)
            saved = directory / "fake-hwclock.data"
            saved.write_bytes(yuri.payloads()["etc/fake-hwclock.data"])
            now = directory / "now"
            env = dict(os.environ, FILE=str(saved), FAKE_NOW_FILE=str(now), PATH=str(directory) + ":/usr/bin:/bin")
            def run(mode):
                subprocess.run(["/bin/sh", str(script), mode], env=env, capture_output=True, text=True, check=True)
            now.write_text("1666396800")  # Old clock observed on the user's board.
            run("load")
            self.assertEqual(int(now.read_text()), yuri.epoch())
            future = yuri.epoch() + 604800
            now.write_text(str(future))
            run("load")
            self.assertEqual(int(now.read_text()), future)
            run("save")
            self.assertEqual(saved.read_text().strip(), "2026-12-18 00:00:00")
            now.write_text("1666396800")
            run("load")
            self.assertEqual(int(now.read_text()), future)


if __name__ == "__main__":
    unittest.main(verbosity=2)
