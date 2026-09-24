#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
#

import contextlib

import ovirtsdk4

from ost_utils import assert_utils

# Engine faults that mean "busy, come back later" - the engine's own advice is to
# retry (e.g. "Host has asynchronous running tasks", "Please try again later").
# Matching is on the rendered fault text: the REST Fault element carries only
# reason/detail, there is no machine-readable code to test (see the i440fx MR).
_RETRYABLE_FAULT_MARKERS = (
    'asynchronous running tasks',
    'related operation is currently in progress',
    'please try again later',
    'please try again in a few minutes',
)


def is_retryable_engine_error(exc):
    """True only for a transient engine fault - a persistent AuthError/NotFoundError/
    TimeoutError must fail immediately instead of being retried for the full timeout."""
    if not isinstance(exc, ovirtsdk4.Error):
        return False
    if isinstance(exc, (ovirtsdk4.AuthError, ovirtsdk4.NotFoundError, ovirtsdk4.TimeoutError)):
        return False
    # case-insensitive: the rendered fault text capitalises the sentence (and a
    # message may embed the phrase mid-sentence), so never match on case
    text = str(exc).lower()
    return any(marker in text for marker in _RETRYABLE_FAULT_MARKERS)


@contextlib.contextmanager
def wait_for_event(engine, event_id, timeout=assert_utils.LONG_TIMEOUT):
    '''
    event_id could either be an int - a single
    event ID or a list - multiple event IDs
    that all will be checked
    '''
    events = engine.events_service()
    last_event = int(events.list(max=2)[0].id)
    if isinstance(event_id, int):
        event_id = [event_id]

    def all_wanted_events_seen():
        # single fetch per poll iteration covering all wanted event codes
        seen = {e.code for e in events.list(from_=last_event)}
        return seen.issuperset(event_id)

    body_error = None
    try:
        yield
    except BaseException as exc:
        # The body raised: that exception is the real cause (e.g. the API call
        # failed synchronously with 'disks are locked'). Re-raise it instead of
        # masking it with the event-wait assertion below.
        body_error = exc
    if body_error is not None:
        raise body_error
    assert assert_utils.true_within(all_wanted_events_seen, timeout, sleep_interval=1)


def engine_sql(ansible_engine, sql):
    """Run a single-value SQL query on the engine DB (peer auth as postgres)."""
    out = ansible_engine.shell(f'sudo -u postgres psql -v ON_ERROR_STOP=1 -d engine -tAc "{sql}"')["stdout"]
    return out.strip()


def wait_for_event_or_expire(engine, event_id, timeout=assert_utils.LONG_TIMEOUT):
    try:
        with wait_for_event(engine, event_id, timeout):
            pass
    except AssertionError:
        pass


def get_jobs_statuses(engine, correlation_id):
    # Gets a list of jobs statuses by the specified correlation id.
    jobs = engine.jobs_service().list(search=f'correlation_id={correlation_id}')
    return {job.status for job in jobs}
