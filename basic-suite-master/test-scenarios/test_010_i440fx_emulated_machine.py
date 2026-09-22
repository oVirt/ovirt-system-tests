#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
# i440fx emulated-machine behavioural tests on a single-distro EL9 cluster:
#   - i440fx VM creation requires an explicit custom_emulated_machine
#   - Q35 VM inherits the cluster default
#   - updating an i440fx VM's bios type to Q35 converts it
#   - scheduler rejects an i440fx VM with an unsupported machine type
#

import logging

import ovirtsdk4 as sdk4
import pytest

from ost_utils import assert_utils
from ost_utils.pytest import order_by

LOGGER = logging.getLogger(__name__)

TEMPLATE_BLANK = 'Blank'
I440FX_VM_NAME = 'i440fx_test_vm'
I440FX_UNPLACEABLE_VM_NAME = 'i440fx_unplaceable_vm'
Q35_INHERIT_VM_NAME = 'q35_inherit_vm'

# EL10-only machine type, absent on EL9 hosts -> scheduler must reject it
I440FX_EL10_MACHINE = 'pc-i440fx-rhel10.0.0'

MB = 2**20

_TEST_LIST = [
    'test_i440fx_vm_without_custom_emulated_machine_is_auto_pinned',
    'test_i440fx_vm_with_custom_emulated_machine_is_accepted',
    'test_q35_vm_inherits_cluster_default',
    'test_update_i440fx_vm_to_q35',
    'test_scheduler_rejects_i440fx_vm_with_unsupported_machine_type',
    'test_cleanup',
]


@order_by(_TEST_LIST)
def test_i440fx_vm_without_custom_emulated_machine_is_auto_pinned(engine_api, ost_cluster_name):
    """i440fx VM with no custom_emulated_machine is accepted and auto-pinned to the
    newest i440fx machine type common to the cluster hosts (here: EL9-only, so
    pc-i440fx-rhel7.6.0).

    The hard rejection ("uses i440fx chipset but has no custom emulated machine
    set") only fires when NO common type exists - a mixed EL9/EL10 cluster - and
    is covered by the mixed suite (test_050) and the Java unit tests.
    """
    engine = engine_api.system_service()
    vms_service = engine.vms_service()

    # clean leftover from an interrupted run
    for stale in vms_service.list(search=f'name={I440FX_VM_NAME}'):
        vms_service.vm_service(stale.id).remove()
        LOGGER.info('Removed leftover VM %s before test', I440FX_VM_NAME)

    vms_service.add(
        sdk4.types.Vm(
            name=I440FX_VM_NAME,
            cluster=sdk4.types.Cluster(name=ost_cluster_name),
            template=sdk4.types.Template(name=TEMPLATE_BLANK),
            bios=sdk4.types.Bios(
                type=sdk4.types.BiosType.I440FX_SEA_BIOS,
            ),
            # intentionally NO custom_emulated_machine - the engine pins it
            memory=256 * MB,
            memory_policy=sdk4.types.MemoryPolicy(
                guaranteed=256 * MB,
                max=256 * MB,
            ),
        )
    )

    vm = vms_service.list(search=f'name={I440FX_VM_NAME}')[0]
    assert vm.custom_emulated_machine == 'pc-i440fx-rhel7.6.0', (
        f'Expected auto-pin to pc-i440fx-rhel7.6.0, got: {vm.custom_emulated_machine}'
    )
    LOGGER.info('i440fx VM without custom_emulated_machine auto-pinned to %s', vm.custom_emulated_machine)

    # remove the VM: test_002 re-creates one with the same name, explicitly pinned
    vms_service.vm_service(vm.id).remove()
    assert assert_utils.true_within_short(lambda: not vms_service.list(search=f'name={I440FX_VM_NAME}'))


@order_by(_TEST_LIST)
def test_i440fx_vm_with_custom_emulated_machine_is_accepted(engine_api, ost_cluster_name):
    """i440fx VM with explicit custom_emulated_machine is accepted and persisted."""
    engine = engine_api.system_service()
    vms_service = engine.vms_service()

    vms_service.add(
        sdk4.types.Vm(
            name=I440FX_VM_NAME,
            cluster=sdk4.types.Cluster(name=ost_cluster_name),
            template=sdk4.types.Template(name=TEMPLATE_BLANK),
            bios=sdk4.types.Bios(
                type=sdk4.types.BiosType.I440FX_SEA_BIOS,
            ),
            custom_emulated_machine='pc-i440fx-rhel7.6.0',
            memory=256 * MB,
            memory_policy=sdk4.types.MemoryPolicy(
                guaranteed=256 * MB,
                max=256 * MB,
            ),
        )
    )

    vm_service = vms_service.vm_service(vms_service.list(search=f'name={I440FX_VM_NAME}')[0].id)
    vm = vm_service.get()
    assert vm.custom_emulated_machine == 'pc-i440fx-rhel7.6.0', (
        f'Expected custom_emulated_machine=pc-i440fx-rhel7.6.0, got: {vm.custom_emulated_machine}'
    )
    assert vm.bios.type == sdk4.types.BiosType.I440FX_SEA_BIOS, f'Expected I440FX_SEA_BIOS, got: {vm.bios.type}'
    LOGGER.info('i440fx VM with custom_emulated_machine accepted and persisted')


@order_by(_TEST_LIST)
def test_q35_vm_inherits_cluster_default(engine_api, ost_cluster_name):
    """Q35 VM with no custom_emulated_machine inherits the cluster Q35 default."""
    engine = engine_api.system_service()
    vms_service = engine.vms_service()

    vms_service.add(
        sdk4.types.Vm(
            name=Q35_INHERIT_VM_NAME,
            cluster=sdk4.types.Cluster(name=ost_cluster_name),
            template=sdk4.types.Template(name=TEMPLATE_BLANK),
            bios=sdk4.types.Bios(
                type=sdk4.types.BiosType.Q35_SEA_BIOS,
            ),
            # no custom_emulated_machine — should inherit cluster default
            memory=256 * MB,
            memory_policy=sdk4.types.MemoryPolicy(
                guaranteed=256 * MB,
                max=256 * MB,
            ),
        )
    )

    vm_service = vms_service.vm_service(vms_service.list(search=f'name={Q35_INHERIT_VM_NAME}')[0].id)
    vm = vm_service.get()
    assert vm.bios.type == sdk4.types.BiosType.Q35_SEA_BIOS, f'Expected Q35_SEA_BIOS, got: {vm.bios.type}'
    assert not vm.custom_emulated_machine, (
        f'Expected no custom_emulated_machine on Q35 VM, got: {vm.custom_emulated_machine}'
    )
    LOGGER.info('Q35 VM inherits cluster default, no custom_emulated_machine set')


@order_by(_TEST_LIST)
def test_update_i440fx_vm_to_q35(engine_api, ost_cluster_name):
    """Updating an i440fx VM's bios type to Q35 converts its devices/disks.

    The engine does NOT clear custom_emulated_machine on a chipset change
    (UpdateVmCommand only converts devices) - and it *rejects* the update if the
    stale i440fx pin is left in place (chipset-mismatch validation). The pin
    must therefore be cleared explicitly in the same update; the REST mapper
    only overwrites the field when the attribute is present, so an empty
    string (not None/omission) is the way to clear it, and the engine treats
    '' as unset throughout.
    """
    engine = engine_api.system_service()
    vms_service = engine.vms_service()

    # i440fx VM created above
    results = vms_service.list(search=f'name={I440FX_VM_NAME}')
    assert results, f'VM {I440FX_VM_NAME} not found'
    vm_service = vms_service.vm_service(results[0].id)

    vm_service.update(
        sdk4.types.Vm(
            bios=sdk4.types.Bios(type=sdk4.types.BiosType.Q35_SEA_BIOS),
            custom_emulated_machine='',
        )
    )

    vm = vm_service.get()
    assert vm.bios.type == sdk4.types.BiosType.Q35_SEA_BIOS, f'Expected Q35_SEA_BIOS after update, got: {vm.bios.type}'
    assert not vm.custom_emulated_machine, (
        f'Expected custom_emulated_machine cleared after Q35 conversion, got: {vm.custom_emulated_machine}'
    )
    LOGGER.info('i440fx VM updated to Q35 (bios=%s)', vm.bios.type)


@order_by(_TEST_LIST)
def test_scheduler_rejects_i440fx_vm_with_unsupported_machine_type(engine_api, ost_cluster_name):
    """i440fx VM with a machine type absent on EL9 hosts is rejected by the scheduler and stays DOWN."""
    engine = engine_api.system_service()
    vms_service = engine.vms_service()

    # clean leftover from an interrupted run
    for stale in vms_service.list(search=f'name={I440FX_UNPLACEABLE_VM_NAME}'):
        vms_service.vm_service(stale.id).remove()

    vms_service.add(
        sdk4.types.Vm(
            name=I440FX_UNPLACEABLE_VM_NAME,
            cluster=sdk4.types.Cluster(name=ost_cluster_name),
            template=sdk4.types.Template(name=TEMPLATE_BLANK),
            bios=sdk4.types.Bios(type=sdk4.types.BiosType.I440FX_SEA_BIOS),
            custom_emulated_machine=I440FX_EL10_MACHINE,
            memory=256 * MB,
            memory_policy=sdk4.types.MemoryPolicy(guaranteed=256 * MB, max=256 * MB),
        )
    )
    vm_id = vms_service.list(search=f'name={I440FX_UNPLACEABLE_VM_NAME}')[0].id
    vm_service = vms_service.vm_service(vm_id)

    # The VM is diskless (Blank template), and the run must reach the scheduler to
    # exercise the placement rejection - but RunVmValidator validates the boot
    # sequence before scheduling: the default HD boot stops earlier with
    # VM_CANNOT_RUN_FROM_DISK_WITHOUT_DISK, and a NETWORK boot needs a NIC
    # (VM_CANNOT_RUN_FROM_NETWORK_WITHOUT_NETWORK). Only HD and NETWORK are
    # validated, so the CD-ROM boot device reaches placement with nothing added.
    # The alternative - attaching a disk - works as well, but needs a storage
    # domain plus an async disk create/attach/detach/remove cycle, i.e. it is
    # slower and leaves more state to clean up than one boot-device setting.
    with pytest.raises(sdk4.Error) as exc_info:
        vm_service.start(
            vm=sdk4.types.Vm(
                os=sdk4.types.OperatingSystem(boot=sdk4.types.Boot(devices=[sdk4.types.BootDevice.CDROM]))
            )
        )

    fault = str(exc_info.value)
    # the scheduler's Emulated-Machine filter rejects the unsupported pin
    assert I440FX_EL10_MACHINE in fault, f'Expected scheduler rejection citing {I440FX_EL10_MACHINE}, got: {fault}'
    assert 'Emulated-Machine' in fault, f'Expected the Emulated-Machine filter rejection, got: {fault}'
    # scheduling placement failure: "no host that satisfies current scheduling
    # constraints" (upstream engine wording, stable across versions)
    assert 'satisfies' in fault, f'Expected scheduling constraint message, got: {fault}'
    assert vm_service.get().status == sdk4.types.VmStatus.DOWN, 'VM should remain DOWN after rejection'
    LOGGER.info('VM with %s rejected by scheduler; fault: %s', I440FX_EL10_MACHINE, fault[:200])

    vm_service.remove()


@order_by(_TEST_LIST)
def test_cleanup(engine_api):
    """Remove VMs created by this test module."""
    engine = engine_api.system_service()
    vms_service = engine.vms_service()

    for name in (I440FX_VM_NAME, Q35_INHERIT_VM_NAME, I440FX_UNPLACEABLE_VM_NAME):
        results = vms_service.list(search=f'name={name}')
        if results:
            vm_service = vms_service.vm_service(results[0].id)
            vm_service.remove()
            LOGGER.info('Removed VM %s', name)
