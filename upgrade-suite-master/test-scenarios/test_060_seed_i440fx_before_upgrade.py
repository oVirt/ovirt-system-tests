#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Engine-upgrade suite: deploy a stock engine, seed pre-existing i440fx data, then upgrade
# (test_061) and verify the DB migration (test_062).
#
# This file seeds the preconditions on the stock engine: a running and a down i440fx VM
# (both without custom_emulated_machine), and records the stock cluster.emulated_machine so
# test_062 can assert the rewrite against what the stock engine actually produced.
#

import logging

import pytest
from ovirtsdk4 import types

from ost_utils import assert_utils
from ost_utils import upgrade_i440fx_utils as i440fx_utils
from ost_utils.engine_utils import engine_sql
from ost_utils.pytest import order_by

LOGGER = logging.getLogger(__name__)

CIRROS_TEMPLATE = 'cirros_template'
RUNNING_VM = 'upgrade_i440fx_running'
DOWN_VM = 'upgrade_i440fx_down'
PRESTATE_FILE = i440fx_utils.PRESTATE_FILE

MB = 2**20

_TEST_LIST = [
    'test_seed_running_i440fx_vm',
    'test_seed_down_i440fx_vm',
    'test_record_pre_upgrade_state',
]


# ---- baseline guard ---------------------------------------------------------


@pytest.fixture(autouse=True, scope='module')
def _skip_if_baseline_ineligible(ansible_engine):
    """Skip the whole seed module when the baseline schema is already at or past the
    migration version: the migration cannot be exercised then, and seeding VMs would
    only set up test_062 to assert against a baseline it never had."""
    i440fx_utils.require_older_baseline(ansible_engine)


# ---- helpers ---------------------------------------------------------------


def _create_i440fx_vm(engine, vms_service, name, cluster_name):
    """Create a plain i440fx VM from cirros without custom_emulated_machine, so the
    upgrade migration is what pins it."""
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
            bios=types.Bios(type=types.BiosType.I440FX_SEA_BIOS),
            memory=512 * MB,
            memory_policy=types.MemoryPolicy(guaranteed=256 * MB),
        )
    )
    vm = vms_service.list(search=f'name={name}')[0]
    vm_service = vms_service.vm_service(vm.id)
    assert assert_utils.equals_within_long(lambda: vm_service.get().status, types.VmStatus.DOWN)
    return vm_service


# ---- seed ------------------------------------------------------------------


@order_by(_TEST_LIST)
def test_seed_running_i440fx_vm(engine_api, ost_cluster_name, ansible_engine):
    engine = engine_api.system_service()
    vms_service = engine.vms_service()

    vm_service = _create_i440fx_vm(engine, vms_service, RUNNING_VM, ost_cluster_name)
    vm_service.start()
    assert assert_utils.equals_within_long(lambda: vm_service.get().status, types.VmStatus.UP)

    # running i440fx VM: dynamic machine set, static custom_emulated_machine still NULL
    custom = engine_sql(ansible_engine, f"select custom_emulated_machine from vm_static where vm_name='{RUNNING_VM}'")
    dynamic = engine_sql(
        ansible_engine,
        f"select vm_dynamic.emulated_machine from vm_dynamic "
        f"join vm_static using (vm_guid) where vm_static.vm_name='{RUNNING_VM}'",
    )
    LOGGER.info(
        'running VM %s: custom_emulated_machine=%r vm_dynamic.emulated_machine=%r', RUNNING_VM, custom, dynamic
    )
    assert custom == '', f'precondition: custom_emulated_machine must be NULL pre-upgrade, got {custom!r}'
    assert 'i440fx' in dynamic, f'running i440fx VM should report an i440fx dynamic machine, got {dynamic!r}'
    LOGGER.info('running i440fx VM seeded')


@order_by(_TEST_LIST)
def test_seed_down_i440fx_vm(engine_api, ost_cluster_name, ansible_engine):
    engine = engine_api.system_service()
    vms_service = engine.vms_service()

    _create_i440fx_vm(engine, vms_service, DOWN_VM, ost_cluster_name)  # left DOWN

    custom = engine_sql(ansible_engine, f"select custom_emulated_machine from vm_static where vm_name='{DOWN_VM}'")
    LOGGER.info('down VM %s: custom_emulated_machine=%r', DOWN_VM, custom)
    assert custom == '', f'precondition: custom_emulated_machine must be NULL pre-upgrade, got {custom!r}'
    LOGGER.info('down i440fx VM seeded')


@order_by(_TEST_LIST)
def test_record_pre_upgrade_state(ansible_engine, ost_cluster_name):
    """Persist the stock cluster.emulated_machine so test_062 can assert the rewrite."""
    cluster_em = engine_sql(ansible_engine, f"select emulated_machine from cluster where name='{ost_cluster_name}'")
    LOGGER.info('pre-upgrade cluster.emulated_machine=%r', cluster_em)
    ansible_engine.shell(f"printf '%s' '{cluster_em}' > {PRESTATE_FILE}")
    stored = ansible_engine.shell(f"cat {PRESTATE_FILE}")["stdout"]
    assert stored == cluster_em, f'pre-state file mismatch: {stored!r} != {cluster_em!r}'
    LOGGER.info('recorded pre-upgrade cluster.emulated_machine to %s', PRESTATE_FILE)
