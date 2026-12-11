#!/bin/sh
# Install Python bindings after native cross-compilation against this rootfs.
set -eu
py=/usr/local/share/pynq-venv/bin/python3
"$py" -c 'import encodings,sys; assert sys.prefix == "/usr/local/share/pynq-venv"'
/sbin/ldconfig

# Use upstream's configured setup.py, then install into the actual PYNQ venv.
cmake -S /build/sources/libiio/bindings/python -B /build/build/pylibiio \
  -DVERSION=0.24 -DPYTHON_EXECUTABLE="$py"
"$py" -m pip wheel --no-index --no-deps --no-build-isolation \
  --wheel-dir /build/wheels /build/build/pylibiio /build/sources/pyadi_iio
"$py" -m pip install --no-index --no-deps \
  /build/wheels/pylibiio-0.24-py3-none-any.whl /build/wheels/pyadi_iio-0.0.15-py3-none-any.whl

# Preserve the upstream notices beside the binary deployment.
mkdir -p /usr/local/share/doc/libresdr-iio
cp /build/sources/libiio/COPYING.txt /usr/local/share/doc/libresdr-iio/libiio-COPYING.txt
cp /build/sources/libiio/COPYING_GPL.txt /usr/local/share/doc/libresdr-iio/libiio-COPYING_GPL.txt
cp /build/sources/libad9361/LICENSE /usr/local/share/doc/libresdr-iio/libad9361-LICENSE
cp /build/sources/pyadi_iio/LICENSE /usr/local/share/doc/libresdr-iio/pyadi-LICENSE
"$py" /build/arm-runtime-check.py
/usr/local/sbin/iiod --version
/usr/local/bin/iio_info --help
