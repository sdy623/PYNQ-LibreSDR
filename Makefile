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
	  'make prepare-tree BUILD_DIR=...     Update maintained rootfs from accepted components' \
	  'make image RUN=my-build            Maintain one AD9361 rootfs tree; deliver .img.gz' \
	  'WSL: set PACKAGING_BUDGET_GIB after checking native VHD backing capacity' \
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

# Explicit corresponding-source collection; never part of normal image builds.
SOURCE_WORK ?= $(CURDIR)/bootkit/work/release-sources
SOURCE_PLAN ?= $(SOURCE_WORK)/ubuntu-complete.json
SOURCE_OUT ?= $(OUT)/release-sources
SOURCE_MAX_GIB ?= 5
SOURCE_RESERVE_GIB ?= 4
SOURCE_JOBS ?= 4
.PHONY: release-source-plan release-source-fetch release-source-pack
release-source-plan:
	@test -n "$(SOURCE_INVENTORY)" || { echo 'Set SOURCE_INVENTORY to the composed rootfs-packages.json'; exit 2; }
	@$(PYTHON) -B tools/release/ubuntu_sources.py plan --inventory "$(SOURCE_INVENTORY)" --cache "$(SOURCE_WORK)/indexes" --output "$(SOURCE_WORK)/ubuntu-plan.json"
	@$(PYTHON) -B tools/release/resolve_launchpad.py --plan "$(SOURCE_WORK)/ubuntu-plan.json" --cache "$(SOURCE_WORK)/launchpad" --output "$(SOURCE_PLAN)"
release-source-fetch:
	@$(PYTHON) -B tools/release/ubuntu_sources.py fetch --plan "$(SOURCE_PLAN)" --output "$(SOURCE_OUT)/pool" --max-gib "$(SOURCE_MAX_GIB)" --reserve-gib "$(SOURCE_RESERVE_GIB)" --jobs "$(SOURCE_JOBS)"
release-source-pack:
	@$(PYTHON) -B tools/release/pack_sources.py --plan "$(SOURCE_PLAN)" --receipt "$(SOURCE_OUT)/pool/receipt.json" --pool-root "$(SOURCE_OUT)/pool" --output "$(SOURCE_OUT)/assets" --prefix sources-ubuntu --max-gib 1 --reserve-gib "$(SOURCE_RESERVE_GIB)"
