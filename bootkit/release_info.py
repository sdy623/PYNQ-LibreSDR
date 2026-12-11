"""Release metadata shared by build outputs; the kernel ABI is not renamed."""
from datetime import datetime
import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def metadata():
    return json.loads((REPO / "release.json").read_text(encoding="utf-8-sig"))


def epoch():
    return int(datetime.fromisoformat(metadata()["initial_time_utc"].replace("Z", "+00:00")).timestamp())
