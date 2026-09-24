#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
#

import ipaddress

import pytest

from ost_utils.shell import shell


@pytest.fixture(scope="session")
def get_guest_dhcp_lease_ip():
    """Returns a resolver from a guest VM's MAC address to its DHCP-leased
    IPv4 address, by querying the active leases of every local libvirt
    network. Empty string while the guest has no lease (e.g. not booted yet).

    IPv4-only by construction: the tables also hold 'ipv6' rows, which are
    skipped so an IPv6 lease can never be returned to an IPv4 caller."""

    def get_ip(mac):
        nets = [n.strip() for n in shell(['virsh', 'net-list', '--name']).splitlines() if n.strip()]
        for net in nets:
            # table columns: Expiry Time, MAC address, Protocol, IP address, Hostname, Client ID
            for line in shell(['virsh', 'net-dhcp-leases', net]).splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[2].lower() == mac.lower() and parts[3].lower() != 'ipv6':
                    return parts[4].split('/')[0]
        return ''

    return get_ip


@pytest.fixture(scope="session")
def get_hosts_hostname_for_vm(hosts_service, get_vm_service_for_vm):
    def hostname_for(vm_name):
        vm_service = get_vm_service_for_vm(vm_name)
        host_id = vm_service.get().host.id
        hosts = hosts_service.list(search=f'id={host_id}')
        if len(hosts) != 1:
            raise RuntimeError(f"Could not find host for vm: {vm_name}")
        return hosts[0].name

    return hostname_for


@pytest.fixture(scope="session")
def get_ansible_host_for_vm(ansible_by_hostname, get_hosts_hostname_for_vm):
    def ansible_host_for(vm_name):
        return ansible_by_hostname(get_hosts_hostname_for_vm(vm_name))

    return ansible_host_for


@pytest.fixture(scope="session")
def get_vm_ip(get_ansible_host_for_vm):
    def get_ip(vm_name_or_ip):
        try:
            ipaddress.ip_address(vm_name_or_ip)
            return vm_name_or_ip
        except ValueError:
            ansible_host = get_ansible_host_for_vm(vm_name_or_ip)
            ret = ansible_host.shell(f'dig +short {vm_name_or_ip}')
            return ret["stdout"].strip()

    return get_ip


@pytest.fixture(scope="session")
def get_vm_libvirt_xml(get_ansible_host_for_vm):
    def get_xml(vm_name):
        ansible_host = get_ansible_host_for_vm(vm_name)
        ret = ansible_host.shell(f'virsh -r dumpxml {vm_name}')
        return ret['stdout'].strip()

    return get_xml
