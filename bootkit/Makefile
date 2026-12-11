# Linux host entry. One maintained tree; named runs contain views and receipts.
.DEFAULT_GOAL := help
.NOTPARALLEL:
SHELL := /bin/sh
PYTHON ?= python3
RUN ?= dev
MODE ?= board
DATA_DIR ?= $(HOME)/pynq-libresdr
CACHE ?= $(HOME)/.cache/pynq-libresdr
BUILD_DIR ?= $(CACHE)/buildroot
USERSPACE_DIR ?= $(DATA_DIR)/userspace
# An explicit old ROOTFS_DIR keeps its partition-image contract.
ifeq ($(origin ROOTFS_FORMAT),undefined)
ROOTFS_FORMAT := $(if $(filter undefined,$(origin ROOTFS_DIR)),tree,image)
endif
ROOTFS_DIR ?= $(DATA_DIR)/runs/$(RUN)/rootfs
SCRATCH_ROOT ?= $(CACHE)/scratch
SCRATCH_DIR ?= $(SCRATCH_ROOT)/$(RUN)
OUT ?= $(CURDIR)/dist/libresdr-rev5-pynq-3.0.1-$(RUN)
HARDWARE_DIR ?= $(CURDIR)/inputs/hardware
JOBS ?= 4
ROOTFS_SIZE ?= 8192
KEEP_RAW ?= 0
RF_PROFILE ?= ad9363a
BASELINE_DIR ?=
HOST_DIR ?= $(BUILD_DIR)/host
RF_OUT ?= $(CURDIR)/work/rf-boot-$(RUN)
RECONSTRUCT_R6 ?= 0
HW_DIR ?= $(CACHE)/hardware/rev5-r5
HW_EXPORT ?= $(CURDIR)/work/hardware-$(RUN)
HW_DEPS ?= $(CACHE)/hardware-host-deps
TOOLCHAIN ?=
HANDOFF ?= $(CURDIR)/work/handoff-$(RUN)
DISCOVERY_DIR ?= $(CURDIR)/work/iio-discovery-$(RUN)
RX_ONLY_DIR ?= $(CURDIR)/work/rx-only-$(RUN)
export RUN MODE CACHE BUILD_DIR USERSPACE_DIR ROOTFS_DIR OUT HARDWARE_DIR JOBS ROOTFS_SIZE
export KEEP_RAW RF_PROFILE DATA_DIR ROOTFS_FORMAT SCRATCH_ROOT SCRATCH_DIR
# WSL packaging requires a caller-accounted backing capacity, not virtual df.
ifneq ($(origin PACKAGING_BUDGET_GIB),undefined)
export PACKAGING_BUDGET_GIB
endif
export HW_DIR HW_EXPORT HW_DEPS TOOLCHAIN HANDOFF
export REQUESTED_GOALS := $(MAKECMDGOALS)
DRIVER = "$(PYTHON)" -B recipes.py

.PHONY: help show-config guard bootstrap preflight host-tools check-inputs software kernel kernel-only
.PHONY: userspace rootfs prepare-tree resume-rootfs image package all test test-unit smoke hardware-deps hardware-probe
.PHONY: hardware-prepare hardware hardware-build hardware-export hardware-handoff handoff
.PHONY: discovery-bundle rx-only-fix rf-boot-fix

help show-config:
	@$(DRIVER) $@
guard:
	@$(DRIVER) guard
bootstrap: guard
	@$(DRIVER) bootstrap
preflight:
	@$(DRIVER) preflight
host-tools: bootstrap preflight
	@$(DRIVER) host-tools
check-inputs:
	@$(DRIVER) check-inputs
software: guard check-inputs host-tools
	@$(DRIVER) software
kernel: host-tools
	@$(DRIVER) kernel
kernel-only: kernel

ifeq ($(MODE),kernel)
userspace: kernel
else
userspace: software
endif
	@$(DRIVER) userspace
rootfs: userspace
	@$(DRIVER) rootfs
prepare-tree: guard
	@$(DRIVER) prepare-tree
resume-rootfs: guard
	@$(DRIVER) resume-rootfs
image: rootfs
	@$(DRIVER) image
all: image
package: guard
	@$(DRIVER) package
smoke: host-tools
	@$(DRIVER) smoke
test-unit:
	@$(DRIVER) test-unit
test:
	@$(DRIVER) test
discovery-bundle:
	@"$(PYTHON)" -B discovery_bundle.py --work-dir "$(DISCOVERY_DIR)"
rx-only-fix:
	@"$(PYTHON)" -B target/rx_only.py bundle --output "$(RX_ONLY_DIR)"
rf-boot-fix:
	@"$(PYTHON)" -B rf_compat.py --baseline-dir "$(BASELINE_DIR)" --host-dir "$(HOST_DIR)" --hwh "$(HARDWARE_DIR)/system.hwh" --rf-profile "$(RF_PROFILE)" --output "$(RF_OUT)" $(if $(filter 1,$(RECONSTRUCT_R6)),--reconstruct-r6,)

# These targets never form part of the software/image prerequisite chain.
hardware-deps:
	@$(DRIVER) hardware-deps
hardware-probe: hardware-deps
	@$(DRIVER) hardware-probe
hardware-prepare:
	@$(DRIVER) hardware-prepare
hardware-build: hardware-probe hardware-prepare
	@$(DRIVER) hardware
hardware-export: hardware-build
	@$(DRIVER) hardware-export
hardware: hardware-export
hardware-handoff: kernel
	@$(DRIVER) hardware-handoff
handoff: hardware-handoff

.PHONY: legal-info
legal-info: host-tools
	@$(DRIVER) legal-info
