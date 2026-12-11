# PYNQ-LibreSDR release entry. No target writes a card or accesses a board.
.DEFAULT_GOAL := help
.NOTPARALLEL:
PYTHON ?= python3
RELEASE_VERSION := $(shell $(PYTHON) -c 'import json; print(json.load(open("release.json"))["version"])')
RELEASE_PROFILE := $(shell $(PYTHON) -c 'import json; print(json.load(open("release.json"))["rf_profile"])')
RUN ?= yuri-$(RELEASE_VERSION)
RF_PROFILE ?= $(RELEASE_PROFILE)
OUT ?= $(CURDIR)/dist/$(RELEASE_VERSION)-Yuri
export RUN RF_PROFILE OUT

.PHONY: help sources check-sources source-inventory source-archives import-hardware export-hardware
help:
	@printf '%s\n' 'PYNQ-LibreSDR $(RELEASE_VERSION) (Yuri)' \
	  'make sources                       Initialize exact pinned dependencies in vendor/' \
	  'make bootstrap                     Prepare pinned project-local host tools' \
	  'make preflight                     Check Ubuntu host tools and available space' \
	  'make import-hardware HARDWARE_ARCHIVE=... Import a reviewed release handoff' \
	  'make image RUN=my-build            Build AD9361 rootfs and compressed full SD image' \
	  'make hardware TOOLCHAIN=/path      Separately rebuild approved HDL with Vivado 2022.2' \
	  'make -C bootkit help               Show stages, cache paths, and recovery commands' \
	  'See bootkit/BUILD.md for hardware inputs, source licenses, and release validation.'
sources:
	@$(PYTHON) -B bootkit/vendor_sources.py init
check-sources:
	@$(PYTHON) -B bootkit/vendor_sources.py check
source-inventory:
	@$(PYTHON) -B bootkit/vendor_sources.py inventory
source-archives:
	@$(PYTHON) -B bootkit/vendor_sources.py archives --output "$(OUT)/sources"
import-hardware:
	@test -n "$(HARDWARE_ARCHIVE)" || { echo 'Set HARDWARE_ARCHIVE to the reviewed release tar.gz'; exit 2; }
	@$(PYTHON) -B bootkit/hardware_assets.py import --input "$(HARDWARE_ARCHIVE)" --output "$(CURDIR)/bootkit/inputs/hardware"
export-hardware:
	@test -n "$(HARDWARE_ARCHIVE)" || { echo 'Set HARDWARE_ARCHIVE to a new output tar.gz'; exit 2; }
	@$(PYTHON) -B bootkit/hardware_assets.py export --input "$(CURDIR)/bootkit/inputs/hardware" --output "$(HARDWARE_ARCHIVE)"
%:
	@$(MAKE) -C bootkit $@
