BASE ?=
OUT ?= $(CURDIR)/dist
PYTHON ?= python3

.PHONY: test image
test:
	PYTHONPATH="$(abspath ../../target)" $(PYTHON) -B -m unittest -v test_patch.py
image: test
	@test -n "$(BASE)" || { echo 'Set BASE to the accepted Yuri rc.1 img.gz'; exit 1; }
	$(PYTHON) -B -u build.py "$(BASE)" "$(OUT)"
