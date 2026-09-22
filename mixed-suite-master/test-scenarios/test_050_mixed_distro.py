#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Mixed EL9/EL10 cluster: the EL10 host stays Operational in a Q35-only cluster.
# ost.json pins host-1 to distro "centos10"; engine + host-0 + storage run on the global
# distro. Asserts the per-VM distro override applied, the cluster default is Q35-only, and
# the EL10 host is Up.
#

import logging

import pytest

import ovirtsdk4 as sdk4
from ovirtsdk4 import types

from ost_utils import assert_utils
from ost_utils import host_utils
from ost_utils.pytest import order_by

LOGGER = logging.getLogger(__name__)

EL10_DISTRO = 'centos10'
CIRROS_TEMPLATE = 'cirros_template'
UNPINNED_I440FX_VM = 'mixed_unpinned_i440fx_vm'

_TEST_LIST = [
    'test_per_vm_distro_override_applied',
    'test_cluster_default_emulated_machine_is_q35_only',
    'test_el10_host_is_operational',
    'test_unpinned_i440fx_vm_rejected_on_mixed_cluster',
]


def _el10_vm_names(vm_distros):
    return [name for name, distro in vm_distros.items() if distro == EL10_DISTRO]


@order_by(_TEST_LIST)
def test_per_vm_distro_override_applied(vm_distros):
    """The ost.json per-VM distro override reached the libvirt metadata and is visible in Python."""
    LOGGER.info('vm_distros = %s', vm_distros)
    el10 = _el10_vm_names(vm_distros)
    assert el10, f'No VM reported distro={EL10_DISTRO}; override did not apply: {vm_distros}'
    # vm_distros keys are full libvirt-derived names (e.g. ost-<suite>-host-1)
    assert any(n.endswith('host-1') for n in el10), f'Expected host-1 on {EL10_DISTRO}, got {el10}'
    LOGGER.info('per-VM distro override applied to %s', el10)


@order_by(_TEST_LIST)
def test_cluster_default_emulated_machine_is_q35_only(engine_api, ost_cluster_name):
    """Cluster default chipset is Q35 (no legacy i440fx default). The SDK exposes the
    default chipset as bios_type; a Q35-only cluster reports a Q35 bios_type."""
    clusters_service = engine_api.system_service().clusters_service()
    cluster = clusters_service.list(search=f'name={ost_cluster_name}')[0]
    bios_type = cluster.bios_type
    LOGGER.info('cluster %s bios_type=%r', ost_cluster_name, bios_type)
    assert bios_type is not None, f'cluster {ost_cluster_name} has no bios_type set'
    bios = str(bios_type).lower()
    assert 'i440fx' not in bios, f'cluster default chipset still i440fx (expected Q35): {bios_type!r}'
    assert 'q35' in bios, f'cluster default chipset is not Q35: {bios_type!r}'
    LOGGER.info('cluster default chipset is Q35 (%s)', bios_type)


@order_by(_TEST_LIST)
def test_el10_host_is_operational(engine_api, hosts_service, ost_dc_name, vm_distros):
    """The EL10 host reaches Up/Operational inside the Q35-only cluster."""
    el10 = _el10_vm_names(vm_distros)
    assert el10, f'No EL10 host in vm_distros: {vm_distros}'

    assert assert_utils.true_within_long(lambda: host_utils.all_hosts_up(hosts_service, ost_dc_name))

    hosts = hosts_service.list()
    for short in el10:
        host = next((h for h in hosts if h.name.endswith(short)), None)
        assert host is not None, f'EL10 host {short!r} not found among {[h.name for h in hosts]}'
        status = host.status
        LOGGER.info('EL10 host %s status=%s os=%s', host.name, status, getattr(host.os, 'version', None))
        assert status == types.HostStatus.UP, f'EL10 host {host.name} not Up: status={status}'
    LOGGER.info('EL10 host(s) %s Operational in Q35-only cluster', el10)


@order_by(_TEST_LIST)
def test_unpinned_i440fx_vm_rejected_on_mixed_cluster(engine_api, ost_cluster_name):
    """Creating an unpinned i440fx VM in the mixed EL9/EL10 cluster must be rejected:
    the cluster is at 4.8 (Q35-only default), an i440fx-bios VM needs an explicit pin,
    and no i440fx machine type is common to both hosts (EL9 has pc-i440fx-rhel7.6.0,
    EL10 has pc-i440fx-rhel10.0.0) - so the engine cannot auto-pin either. This is
    the only suite where that rejection path is reachable: an all-EL9 cluster always
    has a common type and auto-pins instead.
    """
    engine = engine_api.system_service()
    vms_service = engine.vms_service()

    with pytest.raises(sdk4.Error) as exc_info:
        vms_service.add(
            types.Vm(
                name=UNPINNED_I440FX_VM,
                cluster=types.Cluster(name=ost_cluster_name),
                template=types.Template(name=CIRROS_TEMPLATE),
                bios=types.Bios(type=types.BiosType.I440FX_SEA_BIOS),
                # intentionally NO custom_emulated_machine
                memory=256 * 2**20,
            )
        )

    fault = str(exc_info.value)
    assert (
        'uses i440fx chipset but has no custom emulated machine set' in fault
    ), f'Expected unpinned-i440fx rejection on the mixed cluster, got: {fault}'
    assert not vms_service.list(
        search=f'name={UNPINNED_I440FX_VM}'
    ), 'no VM must be created when the unpinned-i440fx rejection fires'
    LOGGER.info('unpinned i440fx VM correctly rejected on the mixed cluster: %s', fault[:200])
