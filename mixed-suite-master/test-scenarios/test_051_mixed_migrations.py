#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Cross-version live migration in a mixed EL9/EL10 cluster:
#   - an i440fx VM on an EL9-only machine type cannot migrate EL9 -> EL10 (scheduler rejects it).
#   - a Q35 VM on a machine type common to both migrates EL9 <-> EL10.
# Needs the mixed-suite bootstrap: Q35-only cluster, host-0 on EL9, host-1 on EL10, cirros_template.
#

import json
import logging
import uuid

import ovirtsdk4 as sdk4
import pytest
from ovirtsdk4 import types

from ost_utils import assert_utils, test_utils
from ost_utils.pytest import order_by

LOGGER = logging.getLogger(__name__)

CIRROS_TEMPLATE = 'cirros_template'

I440FX_VM_NAME = 'mixed_i440fx_vm'
Q35_VM_NAME = 'mixed_q35_vm'

# EL9-only i440fx machine type: present on EL9 hosts, removed on EL10 -> not common.
I440FX_EL9_MACHINE = 'pc-i440fx-rhel7.6.0'

MB = 2**20
_TEST_LIST = [
    'test_i440fx_vm_runs_on_el9_host',
    'test_i440fx_migration_to_el10_is_blocked',
    'test_q35_vm_migrates_el9_to_el10_and_back',
    'test_cleanup',
]


# ---- helpers ---------------------------------------------------------------


def _engine_host_names(vm_distros):
    """Map distro -> engine host name. Engine host name == inventory name == the
    vm_distros key (ost-<suite>-host-N)."""
    el10 = next((n for n, d in vm_distros.items() if d == 'centos10' and 'host' in n), None)
    el9 = next((n for n, d in vm_distros.items() if d != 'centos10' and 'host' in n), None)
    return el9, el10


def _q35_machine_for_cluster(engine, cluster_name):
    """Resolve the cluster's default Q35 machine type from the engine config.
    ClusterEmulatedMachines is a comma-separated list of supported machine
    types per compatibility version; pick the pc-q35-rhel* entry."""
    cluster = engine.clusters_service().list(search=f'name={cluster_name}')[0]
    version = f'{cluster.version.major}.{cluster.version.minor}'
    option = engine.options_service().option_service('ClusterEmulatedMachines').get(version=version)
    # the config API brackets list-valued options: "[a, b]" — strip them
    raw = option.values[0].value.strip().strip('[]')
    machines = [m.strip() for m in raw.split(',') if m.strip()]
    q35 = next((m for m in machines if m.startswith('pc-q35-rhel')), None)
    assert q35, f'no pc-q35-rhel* machine in ClusterEmulatedMachines for {version}: {machines}'
    return q35


def _current_host_name(engine, vm_service):
    host = vm_service.get().host
    if host is None:
        return None
    return engine.hosts_service().list(search=f'id={host.id}')[0].name


def _create_vm_from_cirros(engine, vms_service, name, cluster_name, bios_type, machine):
    for stale in vms_service.list(search=f'name={name}'):
        s = vms_service.vm_service(stale.id)
        try:
            if s.get().status != types.VmStatus.DOWN:
                s.stop()
                assert assert_utils.equals_within_long(lambda s=s: s.get().status, types.VmStatus.DOWN)
        finally:
            s.remove()

    vms_service.add(
        types.Vm(
            name=name,
            cluster=types.Cluster(name=cluster_name),
            template=types.Template(name=CIRROS_TEMPLATE),
            use_latest_template_version=True,
            bios=types.Bios(type=bios_type),
            custom_emulated_machine=machine,
            memory=512 * MB,
            memory_policy=types.MemoryPolicy(guaranteed=256 * MB),
        )
    )
    vm = vms_service.list(search=f'name={name}')[0]
    vm_service = vms_service.vm_service(vm.id)
    assert assert_utils.equals_within_long(lambda: vm_service.get().status, types.VmStatus.DOWN)

    # VM status DOWN just means "not running" - it does NOT mean the disk cloned from
    # the template has finished being provisioned on storage. Starting too early can
    # race the clone and make VDSM reject the start with "Bad volume specification".
    # Wait for the disk(s) to actually reach OK first.
    disk_services = [
        engine.disks_service().disk_service(a.disk.id) for a in vm_service.disk_attachments_service().list()
    ]
    assert assert_utils.true_within_short(
        lambda: all(disk_service.get().status == types.DiskStatus.OK for disk_service in disk_services)
    )
    return vm_service


def _migrate(engine, vm_service, ansible_by_hostname, src_host, dst_host):
    """Migrate and wait until complete: job finished AND source vdsm cleaned the VM. Without
    the source-cleanup wait, a fast round-trip back fails with 'Virtual machine already exists'."""
    vm_id = vm_service.get().id
    cid = str(uuid.uuid4())
    vm_service.migrate(host=types.Host(name=dst_host), query={'correlation_id': cid})
    assert assert_utils.true_within_long(lambda: test_utils.all_jobs_finished(engine, cid))

    def vm_cleaned_from_source():
        out = ansible_by_hostname(src_host).shell('vdsm-client Host getVMList')["stdout"]
        return vm_id not in [vm["vmId"] for vm in json.loads(out)]

    assert assert_utils.true_within_short(vm_cleaned_from_source)
    assert assert_utils.equals_within_long(lambda: vm_service.get().status, types.VmStatus.UP)
    assert _current_host_name(engine, vm_service) == dst_host


# ---- tests -----------------------------------------------------------------


@order_by(_TEST_LIST)
def test_i440fx_vm_runs_on_el9_host(engine_api, ost_cluster_name, vm_distros):
    """An i440fx VM pinned to an EL9-only machine type starts only on the EL9 host."""
    engine = engine_api.system_service()
    vms_service = engine.vms_service()
    el9_host, el10_host = _engine_host_names(vm_distros)
    assert el9_host and el10_host, f'need both EL9 and EL10 hosts, got {vm_distros}'

    vm_service = _create_vm_from_cirros(
        engine,
        vms_service,
        I440FX_VM_NAME,
        ost_cluster_name,
        types.BiosType.I440FX_SEA_BIOS,
        I440FX_EL9_MACHINE,
    )
    vm_service.start()
    assert assert_utils.equals_within_long(lambda: vm_service.get().status, types.VmStatus.UP)

    running_on = _current_host_name(engine, vm_service)
    LOGGER.info('i440fx VM running on %s (EL9 host=%s, EL10 host=%s)', running_on, el9_host, el10_host)
    assert running_on == el9_host, f'i440fx VM should only run on the EL9 host, got {running_on}'
    LOGGER.info('i440fx VM up on EL9 host %s', el9_host)


@order_by(_TEST_LIST)
def test_i440fx_migration_to_el10_is_blocked(engine_api, vm_distros):
    """Migrating the running i440fx VM to the EL10 host is rejected; the VM stays on EL9."""
    engine = engine_api.system_service()
    el9_host, el10_host = _engine_host_names(vm_distros)
    vm_service = test_utils.get_vm_service(engine, I440FX_VM_NAME)

    with pytest.raises(sdk4.Error) as exc_info:
        vm_service.migrate(host=types.Host(name=el10_host))
    fault = str(exc_info.value)
    LOGGER.info('migrate fault: %s', fault[:300])
    # VM_CANNOT_MIGRATE_I440FX_ACROSS_RHEL_VERSIONS: bump this substring together
    # with that EngineMessage text (ovirt-engine AppErrors.properties)
    assert 'cannot be live-migrated' in fault, f'Expected i440fx cross-RHEL migration rejection, got: {fault}'

    # VM unaffected: still UP on the EL9 host.
    assert vm_service.get().status == types.VmStatus.UP, 'i440fx VM should stay UP after blocked migration'
    assert _current_host_name(engine, vm_service) == el9_host, 'i440fx VM should remain on the EL9 host'
    LOGGER.info('EL9->EL10 i440fx migration blocked, VM still up on %s', el9_host)


@order_by(_TEST_LIST)
def test_q35_vm_migrates_el9_to_el10_and_back(engine_api, ost_cluster_name, vm_distros, ansible_by_hostname):
    """A Q35 VM on a machine type common to EL9 and EL10 migrates EL9 -> EL10 and back."""
    engine = engine_api.system_service()
    vms_service = engine.vms_service()
    el9_host, el10_host = _engine_host_names(vm_distros)

    q35_machine = _q35_machine_for_cluster(engine, ost_cluster_name)
    LOGGER.info('cluster Q35 machine type resolved to %s', q35_machine)
    vm_service = _create_vm_from_cirros(
        engine,
        vms_service,
        Q35_VM_NAME,
        ost_cluster_name,
        types.BiosType.Q35_SEA_BIOS,
        q35_machine,
    )
    vm_service.start()
    assert assert_utils.equals_within_long(lambda: vm_service.get().status, types.VmStatus.UP)

    # normalize: begin on the EL9 host
    start_host = _current_host_name(engine, vm_service)
    if start_host != el9_host:
        _migrate(engine, vm_service, ansible_by_hostname, start_host, el9_host)
    LOGGER.info('Q35 VM up on EL9 host %s', el9_host)

    _migrate(engine, vm_service, ansible_by_hostname, el9_host, el10_host)
    LOGGER.info('Q35 VM migrated EL9->EL10 (%s)', el10_host)

    _migrate(engine, vm_service, ansible_by_hostname, el10_host, el9_host)
    LOGGER.info('Q35 VM migrated EL9<->EL10 both ways')


@order_by(_TEST_LIST)
def test_cleanup(engine_api):
    engine = engine_api.system_service()
    vms_service = engine.vms_service()
    for name in (I440FX_VM_NAME, Q35_VM_NAME):
        for vm in vms_service.list(search=f'name={name}'):
            s = vms_service.vm_service(vm.id)
            try:
                if s.get().status != types.VmStatus.DOWN:
                    s.stop()
                    assert assert_utils.equals_within_long(lambda s=s: s.get().status, types.VmStatus.DOWN)
            finally:
                s.remove()
    LOGGER.info('cleanup done')
