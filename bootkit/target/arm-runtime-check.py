"""User-mode imports only; no IIO context, PL reset, overlay load or capture."""
import ctypes
import importlib.metadata
import json
import platform
import struct
from pathlib import Path

import iio
import notebook
import numpy
import pynq

ctypes.CDLL("libad9361.so.0")
report = dict(
    evidence="VERIFIED_QEMU_ARM_USERSPACE",
    machine=platform.machine(), pointer_bits=struct.calcsize("P") * 8,
    libiio_version=list(iio.version[:2]), libad9361_loaded=True,
    packages={name: importlib.metadata.version(name) for name in
              ("pynq", "notebook", "numpy", "pylibiio", "pyadi-iio", "setuptools")},
    imported=["pynq", "notebook", "numpy", "iio"],
    pyadi_import="PENDING_ON_ADI_BOARD", iio_capture="PENDING", cold_boot="PENDING",
)
Path("/build/arm-runtime.json").write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps(report, indent=2))
