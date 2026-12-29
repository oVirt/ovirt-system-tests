#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Helpers for the i440fx engine-upgrade tests (test_060..test_063).
#

import logging

import pytest

from ost_utils.engine_utils import engine_sql

LOGGER = logging.getLogger(__name__)

# dbscripts/upgrade/ script that pins pre-existing i440fx VMs and normalises the
# cluster default on upgrade. Number must match the engine build under test
# (ovirt-engine!83 currently ships 04_05_0370).
MIGRATION_SCRIPT = '04_05_0370_migrate_i440fx_vms_and_cluster_defaults.sql'
# '04_05_0370_migrate_i440fx_vms_and_cluster_defaults.sql' -> '04050370'
MIGRATION_VERSION = ''.join(MIGRATION_SCRIPT.split('_', 3)[:3])

# pre-upgrade cluster.emulated_machine recorded by test_060 for test_062
PRESTATE_FILE = '/var/tmp/ost_pre_upgrade_cluster_em.txt'


def baseline_schema_version(ansible_engine):
    return engine_sql(ansible_engine, 'select max(version) from schema_version')


def require_older_baseline(ansible_engine):
    """Skip the i440fx upgrade tests unless the baseline engine schema is strictly
    older than the migration's version.

    engine-setup skips upgrade scripts whose version <= the DB's current schema
    version, so a baseline that is already at or past the migration version cannot
    exercise it - regardless of whether that is due to the i440fx migration itself
    or to any later, unrelated migration.

    On skip, also drop a stale PRESTATE_FILE so a resumed/reused environment cannot
    accidentally run test_062's post-upgrade assertions against a mismatched baseline.
    """
    baseline = baseline_schema_version(ansible_engine)
    LOGGER.info('baseline schema_version: %r (i440fx migration version: %s)', baseline, MIGRATION_VERSION)
    # compare inside SQL (both operands are the zero-padded strings as recorded)
    # rather than shell-side lexicographic comparison
    eligible = engine_sql(ansible_engine, f'select max(version) < \'{MIGRATION_VERSION}\' from schema_version')
    if eligible != 't':
        ansible_engine.shell(f'rm -f {PRESTATE_FILE}')
        pytest.skip(
            f'i440fx upgrade test requires a schema older than {MIGRATION_VERSION}; '
            f'baseline is {baseline}, so the migration cannot be exercised'
        )
