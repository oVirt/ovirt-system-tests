#
# Copyright oVirt Authors
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Cluster compatibility-version raise in a mixed EL9/EL10 environment. Runs LAST in the
# mixed suite (after test_051's cross-version migrations) because both hosts are moved
# out of the main cluster and restored at the end.
#
# Both raise scenarios need a cluster whose compatibility version starts BELOW 4.8 and
# gets raised across the 4.8 boundary. The shared OST Data Center is created directly at
# 4.8 (see ost_utils.versioning._DC_VERSION), and a cluster can never be created below
# its Data Center's version - so a dedicated Data Center (its own small NFS export, its
# own cirros template) is set up once at the top of this scenario and torn down at the
# end, alongside the two 4.7 clusters that live in it.
#
# Scenario A - mixed raise preserves the pin:
#   a 4.7 cluster containing the EL9 and the EL10 host + a down unpinned i440fx VM
#   raises to 4.8. The pin is preserved (pc-i440fx-rhel7.6.0: the EL9 host can still
#   run it - working VMs are never retargeted), the cluster default becomes Q35-only,
#   and the VM afterwards runs only on the EL9 host (EL10 migration is rejected).
#
# Scenario B - EL10-only raise revives a dead pin:
#   a 4.7 cluster containing only the EL10 host + a down unpinned i440fx VM (whose
#   derivable machine type pc-i440fx-rhel7.6.0 no host can run) raises to 4.8. The
#   engine retargets the pin to the newest common i440fx machine type
#   (pc-i440fx-rhel10.0.0), audits the retarget, and the VM then starts on the EL10
#   host.
#
# Both hosts are returned to the main cluster and the dedicated Data Center is removed
# at the end.
#

import logging
import time

import ovirtsdk4 as sdk4
import pytest
from ovirtsdk4 import types

from ost_utils import assert_utils, engine_utils, test_utils
from ost_utils.ansible import AnsibleExecutionError
from ost_utils.ansible.collection import CollectionMapper, image_template
from ost_utils.engine_utils import engine_sql
from ost_utils.pytest import order_by
from ost_utils.storage_utils import nfs

LOGGER = logging.getLogger(__name__)

RAISE_DC = "i440fx_raise_dc"
RAISE_SD_NAME = "i440fx_raise_nfs"
RAISE_SD_PATH = "/exports/nfs/i440fx_raise"
MIXED_RAISE_CLUSTER = "mixed_raise_cluster"
EL10_RAISE_CLUSTER = "el10_raise_cluster"
MIXED_VM = "mixed_preserved_vm"
EL10_VM = "el10_retargeted_vm"
EL10_AUTOPIN_VM = "el10_autopin_vm"
CIRROS_TEMPLATE = "i440fx_raise_cirros_template"
CIRROS_DISK = "i440fx_raise_cirros_disk"
CIRROS_IMAGE_PATH = "/usr/share/ovirt-system-tests/cirros.img"

EL9_I440FX_MACHINE = "pc-i440fx-rhel7.6.0"
EL10_I440FX_MACHINE = "pc-i440fx-rhel10.0.0"

# AuditLogType CLUSTER_UPDATE_I440FX_*: VM_PINNED / DEFAULT_MIGRATED / VM_RETARGETED
# Numbers must match the engine build under test - ovirt-engine!83 (branch i440fx)
# currently has them at 15019/15020/15022; rebase bumps the neighbourhood, re-check
# AuditLogType.java before blaming a test failure on the feature.
VM_PINNED_EVENT = 15019
DEFAULT_MIGRATED_EVENT = 15020
VM_RETARGETED_EVENT = 15022

MB = 2**20

_TEST_LIST = [
    # one-time setup: a dedicated 4.7 Data Center (the shared OST DC is already 4.8)
    "test_create_raise_dc",
    # scenario A: mixed EL9+EL10 raise preserves the pin
    "test_create_mixed_raise_cluster",
    "test_move_both_hosts_into_mixed_cluster",
    "test_setup_raise_storage_and_template",
    "test_seed_mixed_unpinned_vm",
    "test_raise_mixed_cluster_succeeds",
    "test_preserved_vm_runs_on_el9_only",
    "test_restore_hosts_after_mixed_raise",
    # scenario B: EL10-only raise retargets a dead pin
    "test_create_el10_raise_cluster",
    "test_move_el10_host_into_el10_cluster",
    "test_seed_el10_unpinned_vm",
    "test_raise_el10_cluster_retargets_dead_pin",
    "test_retargeted_vm_starts_on_el10",
    "test_all_el10_cluster_autopins_unpinned_vm",
    "test_cleanup_and_restore",
    # one-time teardown of the dedicated Data Center
    "test_remove_raise_dc",
]


# ---- helpers ---------------------------------------------------------------


def _engine_host_names(vm_distros):
    """Map distro -> engine host name. Engine host name == inventory name == the
    vm_distros key (ost-<suite>-host-N)."""
    el10 = next((n for n, d in vm_distros.items() if d == "centos10" and "host" in n), None)
    el9 = next((n for n, d in vm_distros.items() if d != "centos10" and "host" in n), None)
    return el9, el10


def _cluster_service(engine, name):
    return test_utils.get_cluster_service(engine, name)


def _host_service_by_name(hosts_service, hostname, dc_name):
    host = next(h for h in hosts_service.list(search=f"datacenter={dc_name}") if h.name.endswith(hostname))
    return hosts_service.host_service(host.id)


def _host_by_name(hosts_service, hostname, dc_name):
    """Like _host_service_by_name, but returns the Host entity itself (needed where
    the SDK requires an actual types.Host, e.g. as the NFS storage domain's mounting
    host) rather than its service."""
    return next(h for h in hosts_service.list(search=f"datacenter={dc_name}") if h.name.endswith(hostname))


def _move_host_to_cluster(hosts_service, hostname, cluster_name, current_dc_name, target_dc_name=None):
    """Deactivate a host, move it to another cluster (possibly in a different Data
    Center) and activate it again.

    An EL10 host may go NonOperational in a 4.7 cluster (if its supported cluster
    levels do not include 4.7); that is accepted here — its capabilities (and hence
    its supported emulated machines) are already reported and that is all the
    raise-time migration needs from it.
    """
    host_service = _host_service_by_name(hosts_service, hostname, current_dc_name)

    # A host can briefly reject deactivation right after a VM stop/migration attempt
    # with "Host has asynchronous running tasks" - the engine's own error message
    # says to wait and retry, so do exactly that instead of failing outright.
    # The helper must return True itself: deactivate() can answer with an empty Action
    # (None), and a falsy return would make the wait re-issue a deactivation that has
    # already completed - which the engine rejects with a 409, not a transient error.
    def _deactivate_host():
        host_service.deactivate()
        return True

    if host_service.get().status != types.HostStatus.MAINTENANCE:
        assert assert_utils.true_within_short(
            _deactivate_host,
            allowed_exceptions=[engine_utils.is_retryable_engine_error],
        )
    assert assert_utils.true_within_long(lambda: host_service.get().status == types.HostStatus.MAINTENANCE)
    host_service.update(host=types.Host(cluster=types.Cluster(name=cluster_name)))
    host_service.activate()

    def settled():
        return host_service.get().status in (
            types.HostStatus.UP,
            types.HostStatus.NON_OPERATIONAL,
        )

    assert assert_utils.true_within_long(settled)
    LOGGER.info(
        "host %s moved to cluster %s in dc %s (status=%s)",
        hostname,
        cluster_name,
        target_dc_name or current_dc_name,
        host_service.get().status,
    )


def _ensure_up(hosts_service, hostname, dc_name):
    host_service = _host_service_by_name(hosts_service, hostname, dc_name)
    if host_service.get().status != types.HostStatus.UP:
        host_service.activate()
    assert assert_utils.true_within_long(lambda: host_service.get().status == types.HostStatus.UP)


def _ensure_dc_up(engine, dc_name):
    """Wait for a Data Center to report UP.

    Needed after a host leaves/rejoins the DC: scenario A's restore pulls BOTH hosts
    out of the raise DC, briefly leaving it with no hosts at all ("Non Responsive",
    SPM lost); scenario B then moves the EL10 host back in, which re-elects an SPM
    and re-initializes the DC - but the host-status wait in the move helper only
    covers the host, not the DC. Adding a VM while the DC is still settling fails
    with "Unknown Data Center status".
    """

    def dc_up():
        dcs = engine.data_centers_service().list(search=f"name={dc_name}")
        return dcs[0].status == types.DataCenterStatus.UP if dcs else False

    assert assert_utils.true_within_long(dc_up), f"Data Center {dc_name} never reached UP"


def _current_host_name(engine, vm_service):
    host = vm_service.get().host
    if host is None:
        return None
    return engine.hosts_service().list(search=f"id={host.id}")[0].name


def _create_unpinned_i440fx_vm(engine, vms_service, name, cluster_name):
    """Create a down i440fx VM from cirros WITHOUT custom_emulated_machine."""
    for stale in vms_service.list(search=f"name={name}"):
        s = vms_service.vm_service(stale.id)
        try:
            if s.get().status != types.VmStatus.DOWN:
                s.stop()
                assert assert_utils.equals_within_long(lambda s=s: s.get().status, types.VmStatus.DOWN)
        finally:
            s.remove()

    vms_service.add(
        types.Vm(
            name=name,
            cluster=types.Cluster(name=cluster_name),
            template=types.Template(name=CIRROS_TEMPLATE),
            use_latest_template_version=True,
            bios=types.Bios(type=types.BiosType.I440FX_SEA_BIOS),
            memory=512 * MB,
            memory_policy=types.MemoryPolicy(guaranteed=256 * MB),
        )
    )
    vm = vms_service.list(search=f"name={name}")[0]
    vm_service = vms_service.vm_service(vm.id)
    assert assert_utils.equals_within_long(lambda: vm_service.get().status, types.VmStatus.DOWN)

    # VM status DOWN just means "not running" - it does NOT mean the disk cloned from
    # the template has finished being provisioned on storage. Starting too early can
    # race the clone and make VDSM reject the start with "Bad volume specification".
    # Wait for the disk(s) to actually reach OK first.
    disk_services = [
        engine.disks_service().disk_service(a.disk.id) for a in vm_service.disk_attachments_service().list()
    ]
    assert assert_utils.true_within_short(
        lambda: all(disk_service.get().status == types.DiskStatus.OK for disk_service in disk_services)
    )
    return vm_service


def _stop_and_remove_vms(vms_service, names):
    for name in names:
        for vm in vms_service.list(search=f"name={name}"):
            s = vms_service.vm_service(vm.id)
            try:
                if s.get().status != types.VmStatus.DOWN:
                    s.stop()
                    assert assert_utils.equals_within_long(lambda s=s: s.get().status, types.VmStatus.DOWN)
            finally:
                s.remove()


def _start_with_retry(vm_service, tries=3):
    """Start a VM and wait for UP, retrying on a transient failure.

    Two distinct transient failures are handled, both observed on a host that has
    just been moved into a cluster in another Data Center:

    - the start is accepted but the VM drops back to DOWN within seconds, e.g. a
      disk clone whose volume chain has not synced to the host yet ('Bad volume
      specification');
    - the start is rejected synchronously because VDSM has not finished connecting
      the target Data Center's storage pool: 'Unknown pool id, pool not connected'.
      The engine publishes the host as Up before its pool connection is stable, and
      PrepareImageVDSCommand proxies VDSM's error as a hard VM start failure, so the
      retry has to live here (the pool does connect, seconds later - see the
      pool-connect history in vdsm.log).
    """
    for attempt in range(tries):
        try:
            vm_service.start()
        except sdk4.Error as exc:
            if not _is_transient_start_error(exc) or attempt == tries - 1:
                raise
            LOGGER.warning("VM start rejected transiently (%s) - settling and retrying", exc)
            time.sleep(30)
            continue

        try:
            assert assert_utils.true_within(lambda: vm_service.get().status == types.VmStatus.UP, 90)
            return
        except AssertionError:
            status = vm_service.get().status
            if attempt == tries - 1 or status != types.VmStatus.DOWN:
                # final attempt, or the VM is in some unexpected non-DOWN state:
                # let the caller's long wait produce the real failure
                assert assert_utils.true_within_long(lambda: vm_service.get().status == types.VmStatus.UP)
                return
            LOGGER.warning("VM start failed transiently (status=%s) - settling and retrying", status)
            time.sleep(30)


def _is_transient_start_error(exc):
    """True for the storage-pool race above - the pool connects within seconds."""
    return 'pool not connected' in str(exc).lower()


# ---- one-time setup: a dedicated 4.7 Data Center ---------------------------


@order_by(_TEST_LIST)
def test_create_raise_dc(engine_api, ansible_storage):
    """Create a dedicated, empty 4.7 Data Center with its own tiny NFS export. The
    shared OST Data Center is created directly at 4.8 (see ost_utils.versioning), so
    a cluster starting below 4.8 - the whole point of the raise scenarios below -
    cannot live there. The storage domain and cirros template are set up later, in
    test_setup_raise_storage_and_template, once a host actually sits in this Data
    Center (attaching storage requires an already-Up host in the target DC)."""
    engine = engine_api.system_service()

    for stale in engine.clusters_service().list(search=f"datacenter={RAISE_DC}"):
        engine.clusters_service().cluster_service(stale.id).remove()
    for stale in engine.data_centers_service().list(search=f"name={RAISE_DC}"):
        engine.data_centers_service().data_center_service(stale.id).remove()

    ansible_storage.file(path=RAISE_SD_PATH, state="directory", owner=36, group=36, mode="0755")
    ansible_storage.lineinfile(
        path="/etc/exports",
        line=f'"{RAISE_SD_PATH} *(rw,async,anonuid=36,anongid=36,all_squash)"',
    )
    ansible_storage.shell("exportfs -ra")

    with engine_utils.wait_for_event(engine, 950):  # USER_ADD_STORAGE_POOL
        engine.data_centers_service().add(
            types.DataCenter(
                name=RAISE_DC,
                description="i440fx raise-scenario Data Center",
                local=False,
                version=types.Version(major=4, minor=7),
            )
        )
    LOGGER.info("dedicated raise-scenario Data Center %s created (empty)", RAISE_DC)


# ---- scenario A: mixed raise preserves the pin -----------------------------


@order_by(_TEST_LIST)
def test_create_mixed_raise_cluster(engine_api):
    engine = engine_api.system_service()
    for stale in engine.clusters_service().list(search=f"name={MIXED_RAISE_CLUSTER}"):
        engine.clusters_service().cluster_service(stale.id).remove()

    cluster = engine.clusters_service().add(
        types.Cluster(
            name=MIXED_RAISE_CLUSTER,
            data_center=types.DataCenter(name=RAISE_DC),
            version=types.Version(major=4, minor=7),
            scheduling_policy=types.SchedulingPolicy(name="evenly_distributed"),
        )
    )
    assert (cluster.version.major, cluster.version.minor) == (4, 7)
    LOGGER.info("created cluster %s at 4.7", MIXED_RAISE_CLUSTER)


@order_by(_TEST_LIST)
def test_move_both_hosts_into_mixed_cluster(engine_api, ost_dc_name, vm_distros):
    el9_host, el10_host = _engine_host_names(vm_distros)
    engine = engine_api.system_service()
    _move_host_to_cluster(engine.hosts_service(), el9_host, MIXED_RAISE_CLUSTER, ost_dc_name, RAISE_DC)
    _move_host_to_cluster(engine.hosts_service(), el10_host, MIXED_RAISE_CLUSTER, ost_dc_name, RAISE_DC)


@order_by(_TEST_LIST)
def test_setup_raise_storage_and_template(
    engine_api,
    ansible_engine,
    ansible_inventory,
    engine_fqdn,
    engine_full_username,
    engine_password,
    ssh_key_file,
    sd_nfs_host_storage_name,
    vm_distros,
):
    """Attach the NFS storage domain to the dedicated Data Center and build the
    cirros template used by both raise scenarios. Needs an already-Up host inside
    the Data Center to mount/validate the new storage domain - the EL9 host, just
    moved into MIXED_RAISE_CLUSTER, fits (a 4.7 cluster is fully within its support
    matrix). The template itself is DC-scoped, not cluster-scoped, so scenario B's
    EL10-only cluster (created later, in the same Data Center) can use it too."""
    engine = engine_api.system_service()
    el9_host, _ = _engine_host_names(vm_distros)
    mounting_host = _host_by_name(engine.hosts_service(), el9_host, RAISE_DC)

    nfs.add_domain(
        engine_api,
        RAISE_SD_NAME,
        mounting_host,
        sd_nfs_host_storage_name,
        RAISE_SD_PATH,
        RAISE_DC,
    )

    collection = CollectionMapper(ansible_engine)
    ovirt_auth = collection.ovirt_auth(
        hostname=engine_fqdn,
        username=engine_full_username,
        password=engine_password,
    )["ansible_facts"]["ovirt_auth"]
    # Same transient race as the bootstrap cirros upload: this disk upload starts
    # right after the raise-DC's NFS domain activation, and VDSM may briefly report
    # "Storage domain does not exist" - retry once after cleanup and a short settle.
    upload_kwargs = {
        "auth": ovirt_auth,
        "name": CIRROS_DISK,
        "upload_image_path": CIRROS_IMAGE_PATH,
        "storage_domain": RAISE_SD_NAME,
        "format": "cow",
        "sparse": "true",
        "wait": "true",
        "timeout": 600,
    }
    for attempt in range(2):
        try:
            collection.ovirt_disk(**upload_kwargs)
            break
        except AnsibleExecutionError:
            if attempt == 0:
                LOGGER.warning("raise-DC cirros disk upload failed once - cleaning up and retrying")
                try:
                    collection.ovirt_disk(auth=ovirt_auth, name=CIRROS_DISK, state="absent")
                except AnsibleExecutionError:
                    LOGGER.warning("cleanup of the failed cirros disk failed too; retrying anyway")
                time.sleep(20)
            else:
                raise
    image_template(
        ansible_engine,
        ansible_inventory,
        ssh_key_file,
        engine_fqdn=engine_fqdn,
        engine_user=engine_full_username,
        engine_password=engine_password,
        engine_cafile="/etc/pki/ovirt-engine/ca.pem",
        qcow_url=f"file://{CIRROS_IMAGE_PATH}",
        template_cluster=MIXED_RAISE_CLUSTER,
        template_name=CIRROS_TEMPLATE,
        template_memory="1GiB",
        template_cpu="1",
        template_disk_size="1GiB",
        template_disk_storage=RAISE_SD_NAME,
        template_seal=False,
    )
    assert assert_utils.true_within_long(
        lambda: CIRROS_TEMPLATE in [t.name for t in engine.templates_service().list()]
    )
    LOGGER.info("raise-scenario storage domain and cirros template ready")


@order_by(_TEST_LIST)
def test_seed_mixed_unpinned_vm(engine_api):
    engine = engine_api.system_service()
    _create_unpinned_i440fx_vm(engine, engine.vms_service(), MIXED_VM, MIXED_RAISE_CLUSTER)


@order_by(_TEST_LIST)
def test_raise_mixed_cluster_succeeds(engine_api):
    """Mixed EL9+EL10 raise with an unpinned i440fx VM: the pin is PRESERVED (the EL9
    host can still run pc-i440fx-rhel7.6.0) — working VMs are never retargeted."""
    engine = engine_api.system_service()
    cluster_service = _cluster_service(engine, MIXED_RAISE_CLUSTER)
    with engine_utils.wait_for_event(engine, [VM_PINNED_EVENT, DEFAULT_MIGRATED_EVENT]):
        cluster_service.update(cluster=types.Cluster(version=types.Version(major=4, minor=8)))

    cluster = cluster_service.get()
    assert (cluster.version.major, cluster.version.minor) == (
        4,
        8,
    ), f"mixed cluster should raise to 4.8, got {cluster.version.major}.{cluster.version.minor}"

    vm = engine.vms_service().list(search=f"name={MIXED_VM}")[0]
    assert vm.custom_emulated_machine == EL9_I440FX_MACHINE, (
        f"pin should be preserved as {EL9_I440FX_MACHINE}, got {vm.custom_emulated_machine!r}"
    )
    LOGGER.info("mixed cluster raised to 4.8; VM pinned to %s (preserved)", EL9_I440FX_MACHINE)


@order_by(_TEST_LIST)
def test_preserved_vm_runs_on_el9_only(engine_api, vm_distros):
    """After the raise the preserved VM runs — on the EL9 host only; migrating to the
    EL10 host is rejected because no EL10 host supports pc-i440fx-rhel7.6.0."""
    engine = engine_api.system_service()
    el9_host, el10_host = _engine_host_names(vm_distros)
    vm_service = test_utils.get_vm_service(engine, MIXED_VM)

    # Raising the cluster's compatibility version does not by itself re-validate a
    # host that went NonOperational under the old (lower) version - EL10 was pushed
    # NonOperational when it joined this cluster at 4.7 (see
    # test_move_both_hosts_into_mixed_cluster) and needs an explicit reactivation now
    # that the cluster is 4.8 and fully within its support matrix. Without this, the
    # migrate() below would fail with a trivial "host not Up" error instead of
    # actually exercising the i440fx placement rejection this test is about.
    _ensure_up(engine.hosts_service(), el10_host, RAISE_DC)

    _start_with_retry(vm_service)
    running_on = _current_host_name(engine, vm_service)
    LOGGER.info("preserved VM up on %s (EL9=%s, EL10=%s)", running_on, el9_host, el10_host)
    assert running_on == el9_host, f"preserved VM must run on the EL9 host, got {running_on}"

    with pytest.raises(sdk4.Error) as exc_info:
        vm_service.migrate(host=types.Host(name=el10_host))
    fault = str(exc_info.value).lower()
    LOGGER.info("migrate to EL10 rejected: %s", fault[:200])
    # two possible rejection paths: the migrate itself is rejected
    # (VM_CANNOT_MIGRATE_I440FX_ACROSS_RHEL_VERSIONS) or the EL10 target host
    # fails placement ("no host that satisfies current scheduling constraints")
    assert "cannot be live-migrated" in fault or "satisfies" in fault, (
        f"Expected EL10 placement rejection for the preserved pin, got: {fault}"
    )
    assert assert_utils.equals_within_long(lambda: vm_service.get().status, types.VmStatus.UP)
    assert _current_host_name(engine, vm_service) == el9_host, "preserved VM must stay on the EL9 host"

    vm_service.stop()
    assert assert_utils.equals_within_long(lambda: vm_service.get().status, types.VmStatus.DOWN)


@order_by(_TEST_LIST)
def test_restore_hosts_after_mixed_raise(engine_api, vm_distros):
    """Drop the scenario-A VM and leave both hosts in the raise Data Center.

    The EL9 host deliberately STAYS in MIXED_RAISE_CLUSTER as the Data Center's
    "watchdog": scenario B's el10_raise_cluster renders its only host NonOperational
    by design (an EL10 host in a 4.7 cluster), and a Data Center needs at least one
    UP host to elect an SPM and reach UP - without the watchdog the DC can never
    leave Non Responsive and the engine refuses to create scenario B's VM in it.
    The watchdog sits in a different cluster, so it does not participate in the
    EL10-only raise: the raise gate computes the common i440fx machine across the
    hosts of the cluster being raised (el10_raise_cluster = host-1 only).

    The EL10 host also STAYS in the raise DC: scenario B reuses it there. Bouncing it
    through the main Data Center first elects it SPM of that DC, and a host that is
    SPM cannot be disconnected from its storage pool, so the following move into
    el10_raise_cluster fails with "DisconnectStoragePoolVDS failed: Operation not
    allowed while SPM is active" and leaves the host NonOperational in the target DC.
    The cross-DC move is still exercised where it matters - scenario A brought both
    hosts in from the main DC - and the final restore happens in
    test_cleanup_and_restore, where the watchdog keeps the DC able to hold an SPM.

    MIXED_RAISE_CLUSTER is also left in place - it still owns the cirros template
    that scenario B reuses, and the engine refuses to remove a cluster a template
    is associated with. Both it and the watchdog are cleaned up later: the host in
    test_cleanup_and_restore, the cluster in test_remove_raise_dc.
    """
    engine = engine_api.system_service()
    el9_host, el10_host = _engine_host_names(vm_distros)
    _stop_and_remove_vms(engine.vms_service(), [MIXED_VM])
    LOGGER.info(
        "host %s stays in %s for scenario B; host %s keeps the raise-DC watchdog role",
        el10_host,
        MIXED_RAISE_CLUSTER,
        el9_host,
    )


# ---- scenario B: EL10-only raise revives a dead pin ------------------------


@order_by(_TEST_LIST)
def test_create_el10_raise_cluster(engine_api):
    engine = engine_api.system_service()
    for stale in engine.clusters_service().list(search=f"name={EL10_RAISE_CLUSTER}"):
        engine.clusters_service().cluster_service(stale.id).remove()

    cluster = engine.clusters_service().add(
        types.Cluster(
            name=EL10_RAISE_CLUSTER,
            data_center=types.DataCenter(name=RAISE_DC),
            version=types.Version(major=4, minor=7),
            scheduling_policy=types.SchedulingPolicy(name="evenly_distributed"),
        )
    )
    assert (cluster.version.major, cluster.version.minor) == (4, 7)
    LOGGER.info("created cluster %s at 4.7", EL10_RAISE_CLUSTER)


@order_by(_TEST_LIST)
def test_move_el10_host_into_el10_cluster(engine_api, vm_distros):
    _, el10_host = _engine_host_names(vm_distros)
    engine = engine_api.system_service()
    # intra-DC move: the host never leaves RAISE_DC, so no storage pool is disconnected
    # and no SPM election in the main DC can get in the way (see the note in
    # test_restore_hosts_after_mixed_raise)
    _move_host_to_cluster(engine.hosts_service(), el10_host, EL10_RAISE_CLUSTER, RAISE_DC, RAISE_DC)
    _ensure_dc_up(engine, RAISE_DC)


@order_by(_TEST_LIST)
def test_seed_el10_unpinned_vm(engine_api, ansible_engine, vm_distros):
    engine = engine_api.system_service()
    _ensure_dc_up(engine, RAISE_DC)
    _create_unpinned_i440fx_vm(engine, engine.vms_service(), EL10_VM, EL10_RAISE_CLUSTER)

    cluster = _cluster_service(engine, EL10_RAISE_CLUSTER).get()
    assert (cluster.version.major, cluster.version.minor) == (4, 7), "scenario premise: raise from 4.7"
    vm = engine.vms_service().list(search=f"name={EL10_VM}")[0]
    assert vm.custom_emulated_machine is None, "premise: the VM is unpinned (the raise decides its pin)"

    # The 4.7 dual default is DERIVED at runtime (compat + chipset), not stored:
    # below 4.8 the engine deliberately persists nothing in cluster.emulated_machine
    # (that is the feature's own "below 4.8 nothing changes" semantics), so the
    # stored DB column is NULL here and that is correct (the REST Cluster type does
    # not even expose the attribute). What actually matters for the retarget
    # scenario is how the raise gate will evaluate the premise - against the hosts'
    # supported machine lists (vds_dynamic, the same data
    # GetClusterI440fxCommonMachines reads):
    _, el10_host = _engine_host_names(vm_distros)
    host_machines = engine_sql(
        ansible_engine,
        "select vd.supported_emulated_machines from vds_dynamic vd "
        "join vds_static vs on vs.vds_id = vd.vds_id "
        f"where vs.vds_name = '{el10_host}'",
    )
    assert EL9_I440FX_MACHINE not in host_machines, (
        f"premise: the derivable {EL9_I440FX_MACHINE} must be dead on the EL10-only "
        f"cluster (host supports: {host_machines!r})"
    )
    assert EL10_I440FX_MACHINE in host_machines, (
        f"premise: {EL10_I440FX_MACHINE} must be supported so the raise takes the "
        f"revive/retarget path and not the hard-fail path (host supports: {host_machines!r})"
    )
    LOGGER.info(
        "premise verified: pin dead (%s absent), retarget target present (%s)", EL9_I440FX_MACHINE, EL10_I440FX_MACHINE
    )


@order_by(_TEST_LIST)
def test_raise_el10_cluster_retargets_dead_pin(engine_api, ansible_engine):
    """EL10-only raise: no host can run the derivable pc-i440fx-rhel7.6.0, so the
    engine retargets the pin to the newest common i440fx machine and audits it."""
    engine = engine_api.system_service()
    cluster_service = _cluster_service(engine, EL10_RAISE_CLUSTER)
    with engine_utils.wait_for_event(engine, [VM_RETARGETED_EVENT, DEFAULT_MIGRATED_EVENT]):
        cluster_service.update(cluster=types.Cluster(version=types.Version(major=4, minor=8)))

    cluster = cluster_service.get()
    assert (cluster.version.major, cluster.version.minor) == (4, 8)

    vm = engine.vms_service().list(search=f"name={EL10_VM}")[0]
    assert vm.custom_emulated_machine == EL10_I440FX_MACHINE, (
        f"dead pin should be retargeted to {EL10_I440FX_MACHINE}, got {vm.custom_emulated_machine!r}"
    )

    cluster_em = engine_sql(
        ansible_engine,
        f"select emulated_machine from cluster where name='{EL10_RAISE_CLUSTER}'",
    )
    LOGGER.info("post-raise cluster.emulated_machine=%r", cluster_em)
    assert ";" not in cluster_em and "i440fx" not in cluster_em, (
        f"cluster default must be Q35-only after raise: {cluster_em!r}"
    )
    LOGGER.info("EL10-only cluster raised; dead pin retargeted to %s", EL10_I440FX_MACHINE)


@order_by(_TEST_LIST)
def test_retargeted_vm_starts_on_el10(engine_api, vm_distros, ansible_engine):
    """The retargeted VM starts on the EL10 host and runs pc-i440fx-rhel10.0.0."""
    engine = engine_api.system_service()
    _, el10_host = _engine_host_names(vm_distros)

    _ensure_up(engine.hosts_service(), el10_host, RAISE_DC)

    vm_service = test_utils.get_vm_service(engine, EL10_VM)
    _start_with_retry(vm_service)
    running_on = _current_host_name(engine, vm_service)
    LOGGER.info("retargeted VM up on %s", running_on)
    assert running_on == el10_host, f"retargeted VM must run on the EL10 host, got {running_on}"

    dynamic = engine_sql(
        ansible_engine,
        f"select vm_dynamic.emulated_machine from vm_dynamic "
        f"join vm_static using (vm_guid) where vm_static.vm_name='{EL10_VM}'",
    )
    assert dynamic == EL10_I440FX_MACHINE, f"VM should run {EL10_I440FX_MACHINE} on EL10, got {dynamic!r}"

    vm_service.stop()
    assert assert_utils.equals_within_long(lambda: vm_service.get().status, types.VmStatus.DOWN)


@order_by(_TEST_LIST)
def test_all_el10_cluster_autopins_unpinned_vm(engine_api, vm_distros, ansible_engine):
    """An all-EL10 4.8 cluster auto-pins an unpinned i440fx VM.

    The auto-pin rule (AddVmCommand.autoPinCustomEmulatedMachine) is cluster-level:
    cluster >= 4.8 + i440fx BIOS + no explicit pin -> select the newest i440fx
    machine type common to the cluster's hosts, whatever their distro mix. On the
    mixed EL9/EL10 cluster there is no common type (hence the rejection in
    test_050); on an all-EL10 cluster pc-i440fx-rhel10.0.0 is common and the VM is
    accepted with that pin. Reuses scenario B's EL10_RAISE_CLUSTER, which the raise
    already turned into exactly that: a 4.8 cluster whose only host is the EL10 one.
    """
    engine = engine_api.system_service()
    _, el10_host = _engine_host_names(vm_distros)

    cluster = _cluster_service(engine, EL10_RAISE_CLUSTER).get()
    assert (cluster.version.major, cluster.version.minor) == (4, 8), (
        "premise: scenario B already raised the EL10-only cluster to 4.8"
    )

    _create_unpinned_i440fx_vm(engine, engine.vms_service(), EL10_AUTOPIN_VM, EL10_RAISE_CLUSTER)
    vm = engine.vms_service().list(search=f"name={EL10_AUTOPIN_VM}")[0]
    assert vm.custom_emulated_machine == EL10_I440FX_MACHINE, (
        f"unpinned i440fx VM must auto-pin to {EL10_I440FX_MACHINE} on an all-EL10 "
        f"cluster, got {vm.custom_emulated_machine!r}"
    )
    LOGGER.info("unpinned i440fx VM auto-pinned to %s on the all-EL10 cluster", vm.custom_emulated_machine)

    # the auto-selected pin must actually be runnable on the EL10 host
    _ensure_up(engine.hosts_service(), el10_host, RAISE_DC)
    vm_service = test_utils.get_vm_service(engine, EL10_AUTOPIN_VM)
    _start_with_retry(vm_service)
    assert _current_host_name(engine, vm_service) == el10_host, (
        f"auto-pinned VM must run on the EL10 host, got {_current_host_name(engine, vm_service)}"
    )
    dynamic = engine_sql(
        ansible_engine,
        f"select vm_dynamic.emulated_machine from vm_dynamic "
        f"join vm_static using (vm_guid) where vm_static.vm_name='{EL10_AUTOPIN_VM}'",
    )
    assert dynamic == EL10_I440FX_MACHINE, f"VM should run {EL10_I440FX_MACHINE} on EL10, got {dynamic!r}"

    vm_service.stop()
    assert assert_utils.equals_within_long(lambda: vm_service.get().status, types.VmStatus.DOWN)


@order_by(_TEST_LIST)
def test_cleanup_and_restore(engine_api, ost_dc_name, ost_cluster_name, vm_distros):
    """Remove the scenario-B VM, the cirros template + disk, and return the EL10 host
    to the main cluster.

    The template and its source disk are removed HERE, not in the final teardown:
    removing a template requires the Data Center to be UP, which needs an UP host -
    once both hosts are moved back out, the raise-DC goes Non Responsive and the
    template could never be removed ("Unknown Data Center status").

    The EL9 watchdog host deliberately STAYS in mixed_raise_cluster for now: the
    final teardown (test_remove_raise_dc) needs an UP host in the Data Center to
    elect an SPM so it can deactivate and remove the storage domain. It is moved
    back to the main cluster there, after the storage teardown.
    """
    engine = engine_api.system_service()
    el9_host, el10_host = _engine_host_names(vm_distros)
    clone_disk_ids = [
        attachment.disk.id
        for vm_name in (EL10_VM, EL10_AUTOPIN_VM)
        for attachment in test_utils.get_vm_service(engine, vm_name).disk_attachments_service().list()
    ]
    _stop_and_remove_vms(engine.vms_service(), [EL10_VM, EL10_AUTOPIN_VM])

    # Removing a VM deletes its disk images asynchronously on the storage side -
    # and that deletion is NOT visible in jobs_service (it runs as an engine
    # command with SPM tasks, not a Job). While the clone still exists, the engine
    # refuses to remove the template it was cloned from ("The following Disk(s)
    # are based on it"). So the reliable signal is the disk entity itself: wait
    # until the captured clone disks are actually gone from the API.
    def clone_disks_gone():
        for disk_id in clone_disk_ids:
            try:
                engine.disks_service().disk_service(disk_id).get()
                return False
            except sdk4.NotFoundError:
                continue
        return True

    assert assert_utils.true_within_long(clone_disks_gone), "VM clone disks did not drain"

    for stale in engine.templates_service().list(search=f"name={CIRROS_TEMPLATE}"):
        engine.templates_service().template_service(stale.id).remove()
    assert assert_utils.true_within_long(
        lambda: CIRROS_TEMPLATE not in [t.name for t in engine.templates_service().list()]
    )
    for stale in engine.disks_service().list(search=f"name={CIRROS_DISK}"):
        engine.disks_service().disk_service(stale.id).remove()

    _move_host_to_cluster(engine.hosts_service(), el10_host, ost_cluster_name, RAISE_DC, ost_dc_name)
    _cluster_service(engine, EL10_RAISE_CLUSTER).remove()
    LOGGER.info(
        "host %s back in %s; template and disk removed; cluster %s removed; "
        "host %s stays as the DC watchdog for the storage teardown",
        el10_host,
        ost_cluster_name,
        EL10_RAISE_CLUSTER,
        el9_host,
    )


# ---- one-time teardown of the dedicated Data Center ------------------------


@order_by(_TEST_LIST)
def test_remove_raise_dc(engine_api, ansible_storage, ost_dc_name, ost_cluster_name, vm_distros):
    """Tear down the dedicated Data Center: storage domain, watchdog host, cluster,
    then the DC itself, and finally the NFS export - nothing here is needed by any
    later test.

    Removal order matters, and every step is anchored in a real constraint we hit:
    - the storage domain can only be deactivated/removed while an SPM can run, i.e.
      while the EL9 watchdog host is still in the Data Center keeping it UP;
    - mixed_raise_cluster can only be removed once it is hostless (the watchdog
      leaves after the storage teardown) and once no template is associated with
      it (the template was removed in test_cleanup_and_restore).
    """
    engine = engine_api.system_service()
    el9_host, _ = _engine_host_names(vm_distros)

    # defensive stale cleanup (no-ops after a clean test_cleanup_and_restore)
    for stale in engine.templates_service().list(search=f"name={CIRROS_TEMPLATE}"):
        engine.templates_service().template_service(stale.id).remove()
    for stale in engine.disks_service().list(search=f"name={CIRROS_DISK}"):
        engine.disks_service().disk_service(stale.id).remove()

    # storage teardown first: the watchdog host still keeps the DC UP here
    _ensure_dc_up(engine, RAISE_DC)
    dcs = engine.data_centers_service().list(search=f"name={RAISE_DC}")
    if dcs:
        dc_service = engine.data_centers_service().data_center_service(dcs[0].id)
        attached_sds_service = dc_service.storage_domains_service()
        for sd in attached_sds_service.list():
            sd_service = attached_sds_service.storage_domain_service(sd.id)

            # same shape as _deactivate_host: return True explicitly, and never re-issue
            # a deactivation that already completed (see the comment there)
            def _deactivate_sd(sd_service=sd_service):
                sd_service.deactivate()
                return True

            if sd_service.get().status != types.StorageDomainStatus.MAINTENANCE:
                assert assert_utils.true_within_short(
                    _deactivate_sd,
                    allowed_exceptions=[engine_utils.is_retryable_engine_error],
                )
            assert assert_utils.true_within_long(
                lambda sd_service=sd_service: sd_service.get().status == types.StorageDomainStatus.MAINTENANCE
            )
            sd_service.remove()

    # watchdog no longer needed - move it back, then the hostless cluster, then the DC
    _move_host_to_cluster(engine.hosts_service(), el9_host, ost_cluster_name, RAISE_DC, ost_dc_name)
    for stale in engine.clusters_service().list(search=f"name={MIXED_RAISE_CLUSTER}"):
        engine.clusters_service().cluster_service(stale.id).remove()

    dcs = engine.data_centers_service().list(search=f"name={RAISE_DC}")
    if dcs:
        engine.data_centers_service().data_center_service(dcs[0].id).remove()

    ansible_storage.lineinfile(
        path="/etc/exports",
        line=f'"{RAISE_SD_PATH} *(rw,async,anonuid=36,anongid=36,all_squash)"',
        state="absent",
    )
    ansible_storage.shell("exportfs -ra")
    LOGGER.info("dedicated raise-scenario Data Center %s removed", RAISE_DC)
