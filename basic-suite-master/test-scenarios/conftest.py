#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#

import ipaddress

import pytest


@pytest.fixture(scope="session")
def sd_iscsi_host_ip(storage_ips_for_network, storage_network_name):  # pylint: disable=function-redefined
    return storage_ips_for_network(storage_network_name)[0]


@pytest.fixture(scope="session")
def sd_nfs_host_storage_name(
    storage_hostname,
):  # pylint: disable=function-redefined
    return storage_hostname


@pytest.fixture(scope="session")
def sd_iscsi_ansible_host(
    ansible_storage,
):  # pylint: disable=function-redefined
    return ansible_storage


@pytest.fixture(scope="session")
def get_vm_ip(get_ansible_host_for_vm, engine_api, get_guest_dhcp_lease_ip):  # pylint: disable=function-redefined
    """Override ost_utils' dig-based resolver: the OST cirros image never
    registers its hostname in DNS, so fall back to the VM's libvirt DHCP
    lease (via the MAC of its first NIC) when dig comes up empty."""

    def get_ip(vm_name_or_ip):
        try:
            ipaddress.ip_address(vm_name_or_ip)
            return vm_name_or_ip
        except ValueError:
            pass
        ansible_host = get_ansible_host_for_vm(vm_name_or_ip)
        ret = ansible_host.shell(f'dig +short {vm_name_or_ip}')
        ip = ret["stdout"].strip()
        if ip:
            return ip
        vms_service = engine_api.system_service().vms_service()
        vms = vms_service.list(search=f'name={vm_name_or_ip}')
        if not vms:
            raise RuntimeError(f'No VM named {vm_name_or_ip!r} found while resolving its address')
        vm = vms[0]
        nic_list = vms_service.vm_service(vm.id).nics_service().list()
        if not nic_list:
            return ''
        return get_guest_dhcp_lease_ip(nic_list[0].mac.address)

    return get_ip
