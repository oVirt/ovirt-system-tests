#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Assert the engine-upgrade DB migration pinned pre-existing i440fx machine types and
# rewrote the cluster default to Q35-only.
#

import logging

import pytest
from ovirtsdk4 import types

from ost_utils import test_utils
from ost_utils import upgrade_i440fx_utils as i440fx_utils
from ost_utils.engine_utils import engine_sql
from ost_utils.pytest import order_by

LOGGER = logging.getLogger(__name__)

RUNNING_VM = 'upgrade_i440fx_running'
DOWN_VM = 'upgrade_i440fx_down'
PRESTATE_FILE = i440fx_utils.PRESTATE_FILE

_TEST_LIST = [
    'test_running_i440fx_vm_pinned',
    'test_down_i440fx_vm_pinned',
    'test_cluster_default_rewritten_q35_only',
]


def _pre_cluster_em(ansible_engine):
    """The stock cluster.emulated_machine recorded by test_060 before the upgrade.
    Absent when test_060 was skipped (e.g. a run resumed after it), and then there
    is nothing to compare against - report that instead of treating it as ''."""
    pre_em = ansible_engine.shell(f"cat {PRESTATE_FILE} 2>/dev/null || true")["stdout"].strip()
    if not pre_em:
        pytest.skip(f'{PRESTATE_FILE} missing - test_060 did not record the pre-upgrade state')
    return pre_em


# ---- verify ----------------------------------------------------------------


@order_by(_TEST_LIST)
def test_running_i440fx_vm_pinned(engine_api, ansible_engine):
    """A running i440fx VM gets custom_emulated_machine pinned from its vm_dynamic.emulated_machine."""
    _pre_cluster_em(ansible_engine)  # also skips this test when seeding was skipped
    custom = engine_sql(ansible_engine, f"select custom_emulated_machine from vm_static where vm_name='{RUNNING_VM}'")
    LOGGER.info('running VM %s post-upgrade custom_emulated_machine=%r', RUNNING_VM, custom)
    assert 'i440fx' in custom, f'running i440fx VM should be pinned to an i440fx machine, got {custom!r}'

    # VM must survive the upgrade and stay UP
    engine = engine_api.system_service()
    vm_service = test_utils.get_vm_service(engine, RUNNING_VM)
    assert vm_service.get().status == types.VmStatus.UP, 'running VM should still be UP after upgrade'
    LOGGER.info('running i440fx VM pinned to %s and still UP', custom)


@order_by(_TEST_LIST)
def test_down_i440fx_vm_pinned(ansible_engine):
    """A down i440fx VM gets pinned from cluster.emulated_machine when the stock cluster
    carried an i440fx entry. Asserted conditionally on the recorded pre-upgrade value."""
    pre_em = _pre_cluster_em(ansible_engine)
    custom = engine_sql(ansible_engine, f"select custom_emulated_machine from vm_static where vm_name='{DOWN_VM}'")
    LOGGER.info('down VM %s post-upgrade custom_emulated_machine=%r (pre cluster.em=%r)', DOWN_VM, custom, pre_em)

    if 'i440fx' in pre_em:
        assert 'i440fx' in custom, (
            f'down i440fx VM should be pinned from cluster.emulated_machine {pre_em!r}, got {custom!r}'
        )
        LOGGER.info('down i440fx VM pinned to %s', custom)
    else:
        # stock cluster already Q35-only -> nothing to pin from
        LOGGER.info('stock cluster.emulated_machine %r carried no i440fx entry; down-VM pin not exercised', pre_em)


@order_by(_TEST_LIST)
def test_cluster_default_rewritten_q35_only(ansible_engine, ost_cluster_name):
    """cluster.emulated_machine ends up Q35-only: no i440fx, no ';'-dual. A dual stock
    value must have changed."""
    pre_em = _pre_cluster_em(ansible_engine)
    post_em = engine_sql(ansible_engine, f"select emulated_machine from cluster where name='{ost_cluster_name}'")
    LOGGER.info('cluster.emulated_machine pre=%r post=%r', pre_em, post_em)

    assert ';' not in post_em, f'cluster.emulated_machine must not stay ;-dual after migration, got {post_em!r}'
    assert 'i440fx' not in post_em, f'cluster.emulated_machine must be Q35-only after migration, got {post_em!r}'
    if ';' in pre_em or 'i440fx' in pre_em:
        assert post_em != pre_em, f'cluster.emulated_machine should have been rewritten from {pre_em!r}'
        LOGGER.info('cluster default rewritten %r -> %r (Q35-only)', pre_em, post_em)
    else:
        LOGGER.info('stock cluster default already Q35-only (%r)', post_em)
