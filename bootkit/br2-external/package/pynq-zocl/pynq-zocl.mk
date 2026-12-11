# SPDX-License-Identifier: MIT
PYNQ_ZOCL_VERSION = f5505e402c2ca1ffe45eb6d3a9399b23a0dc8776
PYNQ_ZOCL_SITE = $(call github,Xilinx,XRT,$(PYNQ_ZOCL_VERSION))
PYNQ_ZOCL_LICENSE = GPL-2.0, Apache-2.0
PYNQ_ZOCL_LICENSE_FILES = LICENSE
PYNQ_ZOCL_MODULE_SUBDIRS = src/runtime_src/core/edge/drm/zocl
$(eval $(kernel-module))
$(eval $(generic-package))
