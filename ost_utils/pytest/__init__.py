#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
#

import logging
import os

import pytest

LOGGER = logging.getLogger(__name__)


def pytest_addoption(parser):
    parser.addoption('--custom-repo', action='append')
    parser.addoption('--skip-custom-repos-check', action='store_true')
    parser.addoption('--vdsm-coverage', action='store_true')
    # Target engine build for upgrade tests. Unlike --custom-repo, not applied at deploy;
    # the upgrade test applies it and runs engine-setup.
    parser.addoption('--upgrade-repo', action='append')
    parser.addoption(
        '--no-package-update',
        action='store_true',
        help='Do not update packages from the distro repositories before running the tests',
    )


def pytest_collection_modifyitems(session, config, items):
    def get_item_module(item):
        return item.location[0]

    def get_item_ordering(item):
        mark = item.get_closest_marker('run')
        if not mark:
            raise RuntimeError(f"Some tests don't have ordering defined: {item}")
        return mark.kwargs.get('order')

    def module_uses_item_ordering(module_items):
        return any(item.get_closest_marker('run') for item in module_items)

    items_by_module = {}

    for item in items:
        items_by_module.setdefault(get_item_module(item), []).append(item)

    items[:] = []

    for module in sorted(items_by_module.keys()):
        module_items = items_by_module[module]
        if module_uses_item_ordering(module_items):
            module_items = sorted(module_items, key=get_item_ordering)
        items.extend(module_items)

    resume_after = os.environ.get('OST_RESUME_AFTER')
    if resume_after:
        # skip every test up to and including the named one, so a single
        # pytest session can resume an ordered suite after a failure
        threshold = None
        for item in items:
            # startswith also matches parametrized items (test_foo[param])
            if item.name == resume_after or item.name.startswith(resume_after + '['):
                threshold = get_item_ordering(item)
                break
        if threshold is None:
            raise RuntimeError(f'OST_RESUME_AFTER: test not found in collection: {resume_after}')
        # NOTE: the ordering threshold is global across all collected modules,
        # so OST_RESUME_AFTER is meant for single-suite (ost_run_after) runs
        # where order values are unique; a full multi-module run would skip
        # unrelated tests sharing low order values.
        for item in items:
            if item.get_closest_marker('run') and get_item_ordering(item) <= threshold:
                item.add_marker(pytest.mark.skip(reason=f'resumed after {resume_after}'))


@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef, request):
    LOGGER.debug(f'Creating fixture: {fixturedef}')
    yield


def order_by(test_list):
    def wrapper(test_fn):
        try:
            idx = test_list.index(test_fn.__name__)
            return pytest.mark.run(order=idx)(test_fn)
        except ValueError:
            return pytest.mark.skip(reason="Not found in test list")(test_fn)

    return wrapper
