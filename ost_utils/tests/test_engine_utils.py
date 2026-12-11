#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Unit tests for the retryable-fault predicate used as an EqualsWithin
# allowed_exceptions entry. The suites pass it straight to assert_utils, so a
# wrong answer either hides a real failure (retried for the whole timeout) or
# fails a transient race outright.
#

import ovirtsdk4

from ost_utils.engine_utils import is_retryable_engine_error


def _fault(detail):
    return ovirtsdk4.Error(f'Fault reason is "Operation Failed". Fault detail is "[{detail}]".')


def test_transient_engine_faults_are_retryable():
    assert is_retryable_engine_error(_fault('Host has asynchronous running tasks')), (
        'a host busy with async tasks is transient - the engine itself says to wait'
    )
    assert is_retryable_engine_error(_fault('Related operation is currently in progress'))
    assert is_retryable_engine_error(
        _fault('Cannot remove Disk. The following disks are locked. Please try again in a few minutes.')
    )


def test_persistent_engine_faults_are_not_retryable():
    assert not is_retryable_engine_error(
        _fault('Cannot switch Host to Maintenance mode. Host is already in Maintenance mode.')
    )
    assert not is_retryable_engine_error(_fault('Cannot remove Storage Domain. It is in use.'))


def test_auth_and_missing_entities_fail_fast_even_with_a_retryable_marker():
    # subclasses of Error that must never be retried, whatever the message says
    for exc_cls in (ovirtsdk4.AuthError, ovirtsdk4.NotFoundError, ovirtsdk4.TimeoutError):
        assert not is_retryable_engine_error(exc_cls('Please try again later'))


def test_non_sdk_exceptions_are_not_retryable():
    assert not is_retryable_engine_error(RuntimeError('Host has asynchronous running tasks'))
