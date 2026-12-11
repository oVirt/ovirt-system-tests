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
        return self.ovirt_driver.find_element(
            By.XPATH,
            '//h1[text()="Welcome to Grafana"] | //span[text()="Welcome to Grafana"]',
        ).is_displayed()

    def get_displayable_name(self):
        return 'Grafana'

    def db_connection(self):
        self.ovirt_driver.xpath_wait_and_click('Open oVirt DWH Datasource', '//*[text()="oVirt DWH"]')
        self.ovirt_driver.xpath_wait_and_click('Save & Test button', '//*[@type="submit"]')
        # make sure that after clicking Save & Test button, "Database Connection OK" is popping up
        try:
            self.ovirt_driver.wait_until(
                '"Database Connection OK" string is present',
                self.ovirt_driver.is_xpath_present,
                '//*[contains(@aria-label, "Data source settings page Alert")]//*[text()="Database Connection OK"]',
            )
            return True
        except TimeoutException as err:
            raise Exception(
                """"Database Connection OK" string is not present. This may mean that the Grafana
                   UI has changed, and we can't be sure if the connection is ok"""
            ) from err
        return False

    def open_dashboard(self, menu, submenu):
        LOGGER.debug('Open dashboard ' + menu + '/' + submenu)
        self.ovirt_driver.xpath_wait_and_click('Grafana logo button', '//*[@alt="Grafana"]')
        if self.ovirt_driver.is_xpath_displayed('//button/span[text()="Discard"]'):
            LOGGER.debug('Confirmation dialog "Unsaved changes" displayed')
            self.ovirt_driver.xpath_click('//button/span[text()="Discard"]')
        self.ovirt_driver.xpath_wait_and_click(
            'Home button',
            '//nav[@aria-label="Search links"]//span[text() = "Home"] | //button[normalize-space()="Home"]',
        )
        self.ovirt_driver.xpath_wait_and_click(menu, f'//*[text() = "{menu}"]')
        self.ovirt_driver.xpath_wait_and_click(submenu, f'//*[text() = "{submenu}"]')

        self.ovirt_driver.wait_until('Breadcrumbs visible', self._is_breadcrumbs_visible, menu, submenu)

    def is_error_visible(self):
        if self.ovirt_driver.is_xpath_present('//app-notifications-list'):
            notifications = self.ovirt_driver.find_elements(By.XPATH, '//app-notifications-list/*')
            return any("Error" in notification.text for notification in notifications)
        if self.ovirt_driver.is_xpath_present('//div[@class = "page-alert-list"]'):
            notifications = self.ovirt_driver.find_elements(
                By.XPATH, '//div[@class = "page-alert-list"]//div[@role = "alert"]'
            )
            return any("Error" in notification.text for notification in notifications)

        LOGGER.warning("Not able to detect error notifications")
        return False

    def _is_breadcrumbs_visible(self, menu, submenu):
        find_element = self.ovirt_driver.find_element
        is_breadcrumb_menu_visible = find_element(
            By.XPATH,
            f'//nav[@aria-label="Search links"]//a[contains(text(), "{menu}")] | //button[text() = "{menu}"]',
        )
        is_breadcrumb_submenu_visible = find_element(
            By.XPATH,
            f'//nav[@aria-label="Search links"]//span[text() = "{submenu}"] | //button[text() = "{submenu}"]',
        )
        return is_breadcrumb_menu_visible and is_breadcrumb_submenu_visible
