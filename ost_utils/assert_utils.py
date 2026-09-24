#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
#

import logging
import time

from ost_utils import utils

LOGGER = logging.getLogger(__name__)

SHORT_TIMEOUT = 3 * 60
LONG_TIMEOUT = 10 * 60


def true_within_short(func, allowed_exceptions=None, error_message=None, sleep_interval=None):
    return equals_within_short(func, True, allowed_exceptions, error_message, sleep_interval)


def equals_within_short(func, expected_value, allowed_exceptions=None, error_message=None, sleep_interval=None):
    return EqualsWithin(
        func,
        expected_value,
        SHORT_TIMEOUT,
        allowed_exceptions,
        error_message,
        sleep_interval,
    )


def true_within_long(func, allowed_exceptions=None, error_message=None, sleep_interval=None):
    return equals_within_long(func, True, allowed_exceptions, error_message, sleep_interval)


def equals_within_long(func, expected_value, allowed_exceptions=None, error_message=None, sleep_interval=None):
    return EqualsWithin(
        func,
        expected_value,
        LONG_TIMEOUT,
        allowed_exceptions,
        error_message,
        sleep_interval,
    )


def true_within(func, timeout, allowed_exceptions=None, error_message=None, sleep_interval=None):
    return EqualsWithin(
        func,
        True,
        timeout,
        allowed_exceptions,
        error_message,
        sleep_interval,
    )


class EqualsWithin:
    def __init__(
        self,
        func,
        expected_value,
        timeout,
        allowed_exceptions=None,
        error_message=None,
        sleep_interval=3,
    ):
        # helpers pass sleep_interval=None positionally when the caller didn't
        # choose one - normalize here so both sleep sites always get an int
        if sleep_interval is None:
            sleep_interval = 3
        self.expected_value = expected_value
        self.error_message = error_message
        self.success_message = f'{func.__name__}() -> {self.expected_value} == ' f'{self.expected_value}'

        self.returned_value = '<no-result-obtained>'
        allowed_exceptions = allowed_exceptions or []
        with utils.EggTimer(timeout) as timer:
            while not timer.elapsed():
                try:
                    self.returned_value = func()
                    if self.returned_value == self.expected_value:
                        break
                except Exception as exc:
                    # an entry may be an exception class or a predicate(exc) -> bool,
                    # so a caller can retry only the transient subset of a class
                    if any(
                        pred(exc) if callable(pred) and not isinstance(pred, type) else isinstance(exc, pred)
                        for pred in allowed_exceptions
                    ):
                        time.sleep(sleep_interval)
                        continue

                    LOGGER.exception('Unexpected exception in %s', func.__name__)
                    raise

                time.sleep(sleep_interval)

        if self.error_message is None:
            self.error_message = (
                f'{func.__name__}() -> {self.returned_value} != ' f'{self.expected_value} after {timeout} seconds'
            )

    def __bool__(self):
        return self.returned_value == self.expected_value

    def __repr__(self):
        return self.success_message if bool(self) else self.error_message
