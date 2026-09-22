#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Upgrade the stock engine to the target build (from --upgrade-repo) and run engine-setup,
# which triggers the DB schema migration. Asserts the engine RPM changed and the migration
# script is present.
#

import logging

import pytest

from ost_utils import assert_utils
from ost_utils.deployment_utils import package_mgmt
from ost_utils.pytest import order_by

LOGGER = logging.getLogger(__name__)

# dbscripts/upgrade/ script that pins pre-existing i440fx VMs and normalises the
# cluster default on upgrade. Number must match the engine build under test
# (ovirt-engine!83 currently ships 04_05_0370); the schema_version prefix is
# derived from it below, so renaming here is all that is needed.
MIGRATION_SCRIPT = '04_05_0370_migrate_i440fx_vms_and_cluster_defaults.sql'
DBSCRIPTS_DIR = '/usr/share/ovirt-engine/dbscripts/upgrade'

_TEST_LIST = ['test_upgrade_engine']


@order_by(_TEST_LIST)
def test_upgrade_engine(request, ansible_engine, working_dir, ost_images_distro):
    upgrade_repos = request.config.getoption('--upgrade-repo')
    if not upgrade_repos:
        pytest.skip('engine-upgrade suite needs --upgrade-repo=<target engine RPMs>')

    engine_rpm_before = ansible_engine.shell('rpm -q ovirt-engine')["stdout"].strip()
    LOGGER.info('engine before upgrade: %s', engine_rpm_before)

    repo_urls = package_mgmt.expand_repos(upgrade_repos, working_dir, ost_images_distro)
    assert repo_urls, f'--upgrade-repo produced no usable repos: {upgrade_repos}'
    package_mgmt.add_custom_repos(ansible_engine, repo_urls, vm_name='engine')

    ansible_engine.shell('dnf clean all')
    # upgrade the whole stack before engine-setup: it validates that ovirt-engine and
    # ovirt-engine-setup versions match. Only --upgrade-repo is enabled now, so this
    # pulls just the target build.
    ansible_engine.shell('dnf -y upgrade --nogpgcheck --disableplugin versionlock')
    ansible_engine.shell(
        'engine-setup --accept-defaults --offline --otopi-environment=OVESETUP_SYSTEM/memCheckEnabled=bool:False'
    )

    def engine_active():
        return ansible_engine.shell('systemctl is-active ovirt-engine || true')["stdout"].strip() == 'active'

    assert assert_utils.true_within_long(engine_active), 'ovirt-engine did not become active after upgrade'

    engine_rpm_after = ansible_engine.shell('rpm -q ovirt-engine')["stdout"].strip()
    LOGGER.info('engine after upgrade: %s', engine_rpm_after)
    assert engine_rpm_after != engine_rpm_before, 'engine RPM unchanged -> upgrade did not happen'

    present = ansible_engine.shell(f'test -f {DBSCRIPTS_DIR}/{MIGRATION_SCRIPT} && echo yes || echo no')[
        "stdout"
    ].strip()
    assert present == 'yes', f'{MIGRATION_SCRIPT} not present after upgrade -> wrong target build'

    # the migration must have EXECUTED, not merely shipped: engine-setup skips
    # upgrade scripts whose version <= the DB's current schema version (a
    # version-number collision with the preinstalled stock engine makes that
    # possible), so assert the script is recorded in schema_version.
    # -v ON_ERROR_STOP=1 makes psql exit non-zero on SQL errors instead of
    # silently returning empty output; string literals use single quotes
    # ("..." is identifier quoting in Postgres, not string quoting)
    # '04_05_0370_....sql' -> '04050370'
    script_version = ''.join(MIGRATION_SCRIPT.split('_', 3)[:3])
    max_version = ansible_engine.shell(
        'sudo -u postgres psql -v ON_ERROR_STOP=1 -d engine -tAc "select max(version) from schema_version"'
    )["stdout"].strip()
    LOGGER.info('current schema_version: %r (migration version: %s)', max_version, script_version)
    # compare versions inside SQL (both operands are the zero-padded strings as
    # recorded) rather than shell-side lexicographic comparison
    advanced = ansible_engine.shell(
        'sudo -u postgres psql -v ON_ERROR_STOP=1 -d engine -tAc '
        f'"select max(version) >= \'{script_version}\' from schema_version"'
    )["stdout"].strip()
    assert advanced == 't', (
        f'schema_version {max_version!r} is below the migration version {script_version} '
        f'-> {MIGRATION_SCRIPT} was skipped (version collision or wrong build), not executed'
    )
    ran = ansible_engine.shell(
        'sudo -u postgres psql -v ON_ERROR_STOP=1 -d engine -tAc '
        f'"select count(*) from schema_version where script like \'%{MIGRATION_SCRIPT}%\'"'
    )["stdout"].strip()
    assert ran == '1', f'{MIGRATION_SCRIPT} not recorded in schema_version -> it was skipped, not executed'
    LOGGER.info(
        'engine upgraded to %s; migration script executed (schema advanced past %s)', engine_rpm_after, script_version
    )
