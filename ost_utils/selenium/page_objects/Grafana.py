#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
import logging

from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By

from .Displayable import Displayable

LOGGER = logging.getLogger(__name__)


class Grafana(Displayable):
    def __init__(self, ovirt_driver):
        super().__init__(ovirt_driver)

    def is_displayed(self):
        # The Grafana login page shows the same "Welcome to Grafana" heading, so
        # the login form must be absent for Grafana to count as logged in.
        if self.ovirt_driver.is_xpath_displayed(
            '//input[@id="username"] | //input[@data-testid="data-testid Username input field"]'
        ):
            return False
        return self._is_any_element_displayed(
            '//h1[text()="Welcome to Grafana"] | //span[text()="Welcome to Grafana"] | '
            '//*[@data-testid="data-testid navigation mega-menu"] | //nav[@aria-label="Search links"]'
        )

    def get_displayable_name(self):
        return 'Grafana'

    def db_connection(self):
        self.ovirt_driver.xpath_wait_and_click('Open oVirt DWH Datasource', '//*[normalize-space()="oVirt DWH"]')
        self.ovirt_driver.xpath_wait_and_click('Save & Test button', '//*[@type="submit"]')
        try:
            self.ovirt_driver.wait_until(
                '"Database Connection OK" string is present',
                self.ovirt_driver.is_xpath_present,
                '//*[normalize-space()="Database Connection OK"]',
            )
            return True
        except TimeoutException:
            raise AssertionError(
                '"Database Connection OK" string is not present after testing the datasource'
            ) from None

    def open_dashboard(self, dashboard_url, title):
        LOGGER.debug('Open dashboard %s', title)
        self.ovirt_driver.get(dashboard_url)
        self.ovirt_driver.wait_until('Dashboard title visible', self._is_dashboard_title_visible, title)

    def wait_for_panel(self, title):
        xpath = f'//*[@data-testid="data-testid Panel header {title}"] | //*[@data-testid="Panel header {title}"]'
        # Some panels only render after nested scroll containers reach the bottom.
        self.ovirt_driver.execute_script(
            'document.querySelectorAll(".scrollbar-view").forEach(e => e.scrollTop = e.scrollHeight);'
        )
        elements = self.ovirt_driver.find_elements(By.XPATH, xpath)
        if elements:
            self.ovirt_driver.execute_script('arguments[0].scrollIntoView({block: "center"});', elements[0])
        self.ovirt_driver.wait_until(
            f'Panel {title} visible',
            self.ovirt_driver.is_xpath_displayed,
            xpath,
        )

    def get_error_messages(self):
        error_elements = self.ovirt_driver.find_elements(
            By.XPATH,
            '//*[@role="alert"] | //app-notifications-list/* | '
            '//*[@data-testid="Panel data error message"] | '
            '//*[contains(@class, "panel-error")] | '
            '//*[contains(text(), "Panel plugin not found") or contains(text(), "Plugin not found") or '
            'contains(text(), "Plugin not installed")]',
        )
        messages = []
        for element in error_elements:
            if not element.is_displayed():
                continue
            message = element.text.strip()
            if (
                message
                and any(marker in message.lower() for marker in ('error', 'failed', 'not found', 'not installed'))
                and message not in messages
            ):
                messages.append(message)
        return messages

    def is_error_visible(self):
        return bool(self.get_error_messages())

    def _is_dashboard_title_visible(self, title):
        return self._is_any_element_displayed(
            f'//h1[normalize-space()="{title}"] | //button[normalize-space()="{title}"] | '
            f'//*[@data-testid="data-testid {title} breadcrumb"]'
        )

    def _is_any_element_displayed(self, xpath):
        return any(element.is_displayed() for element in self.ovirt_driver.find_elements(By.XPATH, xpath))
