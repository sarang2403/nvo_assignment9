"""
security_manager.py
-------------------
Objective 3: Configure security groups and port security to allow
intra-VN and inter-VN communication.

Strategy: Keep it simple — allow all traffic in all directions.

Environment (source before running):
    source /opt/stack/devstack/openrc admin admin
"""

import openstack
import logging
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("security_manager")


def configure_security(vn_data, vm_data):
    """
    Open all traffic on the assignment security group and disable
    port security on every VM port.

    Parameters
    ----------
    vn_data : list[dict]  — output of vn_manager.create_networks()
    vm_data : list[dict]  — output of vm_manager.create_vms()
    """

    log.info("Connecting to OpenStack ...")
    conn = openstack.connect()
    conn.authorize()
    log.info("Authenticated as '%s'.", conn.auth["username"])

    # ------------------------------------------------------------------
    # 1. Find the existing sg-assignment and add allow-all rules
    # ------------------------------------------------------------------
    sg = conn.network.find_security_group("sg-assignment", ignore_missing=True)
    if sg is None:
        raise RuntimeError("Security group 'sg-assignment' not found. Run vm_manager first.")

    allow_all_rules = [
        # Allow all ingress IPv4
        dict(
            security_group_id=sg.id,
            direction="ingress",
            ethertype="IPv4",
            remote_ip_prefix="0.0.0.0/0",
        ),
        # Allow all egress IPv4
        dict(
            security_group_id=sg.id,
            direction="egress",
            ethertype="IPv4",
            remote_ip_prefix="0.0.0.0/0",
        ),
    ]

    for rule in allow_all_rules:
        try:
            conn.network.create_security_group_rule(**rule)
            log.info("Added rule: %s %s", rule["direction"], rule.get("remote_ip_prefix", ""))
        except openstack.exceptions.ConflictException:
            log.info("Rule already exists, skipping.")

    log.info("Security group 'sg-assignment' is now open for all IPv4 traffic.")

    # ------------------------------------------------------------------
    # 2. Disable port security on every VM port
    #    This removes Neutron's anti-spoofing filters entirely,
    #    ensuring inter-VN traffic is never dropped at the port level.
    # ------------------------------------------------------------------
    for vm in vm_data:
        ports = list(conn.network.ports(device_id=vm["vm_id"]))
        for port in ports:
            conn.network.update_port(
                port.id,
                port_security_enabled=False,
                security_groups=[],
            )
            log.info(
                "Disabled port security on port %s (VM '%s').",
                port.id, vm["vm_name"],
            )

    log.info("=== Objective 3 complete: all traffic allowed, port security disabled ===")


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    from vn_manager import create_networks
    from vm_manager import create_vms
    vn_data = create_networks()
    vm_data = create_vms(vn_data)
    configure_security(vn_data, vm_data)
