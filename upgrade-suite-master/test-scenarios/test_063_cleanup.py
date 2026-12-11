#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Tear down seeded VMs.
#

import logging

from ovirtsdk4 import types

from ost_utils import assert_utils
from ost_utils.pytest import order_by

LOGGER = logging.getLogger(__name__)

RUNNING_VM = 'upgrade_i440fx_running'
DOWN_VM = 'upgrade_i440fx_down'

_TEST_LIST = ['test_cleanup']


@order_by(_TEST_LIST)
def test_cleanup(engine_api):
    engine = engine_api.system_service()
    vms_service = engine.vms_service()
    for name in (RUNNING_VM, DOWN_VM):
        for vm in vms_service.list(search=f'name={name}'):
            s = vms_service.vm_service(vm.id)
            try:
                if s.get().status != types.VmStatus.DOWN:
                    s.stop()
                    assert assert_utils.equals_within_long(lambda s=s: s.get().status, types.VmStatus.DOWN)
            finally:
                s.remove()
    LOGGER.info('cleanup done')
