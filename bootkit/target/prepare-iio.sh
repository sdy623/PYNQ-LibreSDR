#!/bin/sh
set -eu
py=/usr/local/share/pynq-venv/bin/python3
"$py" -c 'import encodings,sys; assert sys.prefix == "/usr/local/share/pynq-venv"'
"$py" /build/iio_discovery.py packages --manifest /build/iio-discovery.json --inputs /build/inputs
if [ "$(dpkg-query -W -f='${Status} ${Version}' libaio-dev 2>/dev/null || true)" != 'install ok installed 0.3.112-13build1' ]; then
  dpkg -i /build/inputs/libaio1_0.3.112-13build1_armhf.deb /build/inputs/libaio-dev_0.3.112-13build1_armhf.deb
fi
"$py" -m pip install --no-index --no-deps /build/inputs/setuptools-65.5.1-py3-none-any.whl
