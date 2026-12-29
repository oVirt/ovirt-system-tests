#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Tear down seeded VMs.
#

import logging

import ovirtsdk4
from ovirtsdk4 import types

from ost_utils import assert_utils, test_utils
from ost_utils.pytest import order_by

LOGGER = logging.getLogger(__name__)

RUNNING_VM = 'upgrade_i440fx_running'
DOWN_VM = 'upgrade_i440fx_down'

_TEST_LIST = ['test_cleanup']


def _wait_for_vm_storage_domains(engine, dc_service, vm_service):
    domains_service = dc_service.storage_domains_service()
    for attachment in vm_service.disk_attachments_service().list():
        disk = engine.disks_service().disk_service(attachment.disk.id).get()
        for domain in disk.storage_domains or []:
            domain_service = domains_service.storage_domain_service(domain.id)
            assert assert_utils.equals_within_long(
                lambda domain_service=domain_service: domain_service.get().status,
                types.StorageDomainStatus.ACTIVE,
                allowed_exceptions=[ovirtsdk4.Error],
            )


@order_by(_TEST_LIST)
def test_cleanup(engine_api, ost_dc_name):
    engine = engine_api.system_service()
    dc_service = test_utils.data_center_service(engine, ost_dc_name)
    vms_service = engine.vms_service()
    for name in (RUNNING_VM, DOWN_VM):
        for vm in vms_service.list(search=f'name={name}'):
            s = vms_service.vm_service(vm.id)
            try:
                if s.get().status != types.VmStatus.DOWN:
                    s.stop()
                    assert assert_utils.equals_within_long(lambda s=s: s.get().status, types.VmStatus.DOWN)
            finally:
                _wait_for_vm_storage_domains(engine, dc_service, s)
                s.remove()
    LOGGER.info('cleanup done')
