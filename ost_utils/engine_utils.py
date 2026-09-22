#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
#

import contextlib

from ost_utils import assert_utils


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

    try:
        yield
    finally:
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
