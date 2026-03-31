"""
vm_manager.py
-------------
Objective 2: Automate the creation of multiple VMs within OpenStack.
    a) Single-tenant VMs (same VN) and multi-tenant VMs (different VNs).
    b) All VMs accessible from host and able to reach the Internet via floating IPs.

Environment (source before running):
    source /opt/stack/devstack/openrc admin admin

Depends on:
    - vn_manager.create_networks() output (passed in as argument)
    - openstacksdk (pip install openstacksdk)
"""

import os
import stat
import time
import openstack
import logging
import sys

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("vm_manager")


# ---------------------------------------------------------------------------
# Configuration — matched to your DevStack deployment
# ---------------------------------------------------------------------------

KEYPAIR_NAME    = "assignment-key"
KEY_FILE        = os.path.expanduser("~/nvo/assignment_key.pem")
IMAGE_NAME      = "cirros-0.6.3-x86_64-disk"
FLAVOR_NAME     = "m1.nano"
EXTERNAL_NET    = "public"

# VM definitions:
#   - Single-tenant: vm-1 and vm-2 both on vn-tenant-1
#   - Multi-tenant:  vm-3 on vn-tenant-1, vm-4 on vn-tenant-2
VM_DEFS = [
    {
        "name":         "vm-1",
        "network_name": "vn-tenant-1",
        "description":  "single-tenant A",
    },
    {
        "name":         "vm-2",
        "network_name": "vn-tenant-1",
        "description":  "single-tenant B",
    },
    {
        "name":         "vm-3",
        "network_name": "vn-tenant-1",
        "description":  "multi-tenant A (vn-tenant-1 side)",
    },
    {
        "name":         "vm-4",
        "network_name": "vn-tenant-2",
        "description":  "multi-tenant B (vn-tenant-2 side)",
    },
]

# Seconds to wait for a VM to become ACTIVE before giving up
BOOT_TIMEOUT = 120


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _get_or_create_keypair(conn):
    """
    Return existing keypair or create a new one, saving the private key
    to KEY_FILE with correct permissions (chmod 600).
    """
    existing = conn.compute.find_keypair(KEYPAIR_NAME, ignore_missing=True)
    if existing:
        log.info("Keypair '%s' already exists. Reusing.", KEYPAIR_NAME)
        if not os.path.exists(KEY_FILE):
            log.warning(
                "Keypair exists in OpenStack but '%s' not found locally. "
                "You may not be able to SSH into VMs unless you have the private key.",
                KEY_FILE,
            )
        return existing

    log.info("Creating keypair '%s' ...", KEYPAIR_NAME)
    keypair = conn.compute.create_keypair(name=KEYPAIR_NAME)

    # Write private key to file
    with open(KEY_FILE, "w") as f:
        f.write(keypair.private_key)

    # chmod 600 — SSH refuses keys that are world-readable
    os.chmod(KEY_FILE, stat.S_IRUSR | stat.S_IWUSR)

    log.info("Private key saved to '%s' (chmod 600).", KEY_FILE)
    return keypair


def _get_or_create_security_group(conn):
    """
    Create a minimal security group that allows:
      - ICMP (ping) from anywhere         → host can ping VMs
      - SSH  (tcp/22) from anywhere       → host can SSH into VMs
      - All egress                        → VMs can reach the Internet
    Note: security_manager.py (Objective 3) will extend this with
    intra-VN and inter-VN rules.
    """
    sg_name = "sg-assignment"
    existing = conn.network.find_security_group(sg_name, ignore_missing=True)
    if existing:
        log.info("Security group '%s' already exists. Reusing.", sg_name)
        return existing

    sg = conn.network.create_security_group(
        name=sg_name,
        description="Assignment base SG — ICMP + SSH inbound, all egress",
    )

    rules = [
        # ICMP ingress (ping) from anywhere
        dict(
            security_group_id=sg.id,
            direction="ingress",
            protocol="icmp",
            ethertype="IPv4",
            remote_ip_prefix="0.0.0.0/0",
        ),
        # SSH ingress from anywhere
        dict(
            security_group_id=sg.id,
            direction="ingress",
            protocol="tcp",
            ethertype="IPv4",
            port_range_min=22,
            port_range_max=22,
            remote_ip_prefix="0.0.0.0/0",
        ),
        # Explicit egress
        dict(
            security_group_id=sg.id,
            direction="egress",
            ethertype="IPv4",
            remote_ip_prefix="0.0.0.0/0",
        ),
    ]

    for rule in rules:
        try:
            conn.network.create_security_group_rule(**rule)
        except openstack.exceptions.ConflictException:
            log.info("Security group rule already exists. Skipping.")

    log.info("Created security group '%s' (id=%s).", sg.name, sg.id)
    return sg

def _resolve_network_id(network_name, vn_data):
    """
    Look up the network_id for a given network_name from the vn_manager
    payload. Raises clearly if the name isn't found.
    """
    for vn in vn_data:
        if vn["network_name"] == network_name:
            return vn["network_id"]
    raise ValueError(
        f"Network '{network_name}' not found in vn_data. "
        f"Available: {[v['network_name'] for v in vn_data]}"
    )


def _wait_for_active(conn, server_id, timeout=BOOT_TIMEOUT):
    """
    Poll Nova until the server reaches ACTIVE status or timeout expires.
    Raises RuntimeError on ERROR status or timeout.
    """
    log.info("Waiting for server %s to become ACTIVE ...", server_id)
    deadline = time.time() + timeout
    while time.time() < deadline:
        server = conn.compute.get_server(server_id)
        status = server.status.upper()
        if status == "ACTIVE":
            log.info("Server %s is ACTIVE.", server_id)
            return server
        if status == "ERROR":
            raise RuntimeError(
                f"Server {server_id} entered ERROR state. "
                "Check `openstack server show` for fault details."
            )
        log.info("  ... status=%s, sleeping 5s ...", status)
        time.sleep(5)

    raise RuntimeError(
        f"Server {server_id} did not become ACTIVE within {timeout}s."
    )


def _get_or_create_vm(conn, vm_name, network_id, image, flavor, keypair, sg):
    """
    Return an existing server by name, or create and boot a new one.
    """
    existing = conn.compute.find_server(vm_name, ignore_missing=True)
    if existing:
        log.info("VM '%s' already exists (id=%s). Reusing.", vm_name, existing.id)
        return conn.compute.get_server(existing.id)

    log.info("Creating VM '%s' on network %s ...", vm_name, network_id)
    server = conn.compute.create_server(
        name=vm_name,
        image_id=image.id,
        flavor_id=flavor.id,
        networks=[{"uuid": network_id}],
        key_name=keypair.name,
        security_groups=[{"name": sg.name}],
    )
    server = _wait_for_active(conn, server.id)
    return server


def _assign_floating_ip(conn, server, ext_network_id):
    """
    Assign a floating IP from the public pool to the server using the
    Neutron port-based method (works with newer OpenStack versions).

    Returns the floating IP address string.
    """
    # Check if server already has a floating IP
    for _, addrs in server.addresses.items():
        for addr in addrs:
            if addr.get("OS-EXT-IPS:type") == "floating":
                fip = addr["addr"]
                log.info(
                    "VM '%s' already has floating IP %s. Reusing.",
                    server.name, fip,
                )
                return fip

    # Find the server's Neutron port
    ports = list(conn.network.ports(device_id=server.id))
    if not ports:
        raise RuntimeError(f"No ports found for server '{server.name}' (id={server.id}).")
    port = ports[0]
    log.info("Found port %s for VM '%s'.", port.id, server.name)

    # Allocate a new floating IP from the public pool
    floating_ip = conn.network.create_ip(floating_network_id=ext_network_id)
    log.info(
        "Allocated floating IP %s (id=%s).",
        floating_ip.floating_ip_address, floating_ip.id,
    )

    # Associate floating IP to the port (Neutron method)
    conn.network.update_ip(floating_ip.id, port_id=port.id)
    log.info(
        "Assigned floating IP %s to VM '%s' via port %s.",
        floating_ip.floating_ip_address, server.name, port.id,
    )
    return floating_ip.floating_ip_address

# ---------------------------------------------------------------------------
# Public API — called by main.py
# ---------------------------------------------------------------------------

def create_vms(vn_data):
    """
    Create all VMs defined in VM_DEFS, assign floating IPs, and return
    a list of result dicts for use by security_manager.py.

    Parameters
    ----------
    vn_data : list[dict]
        The return value of vn_manager.create_networks().

    Returns
    -------
    list[dict]  — one entry per VM:
        {
            "vm_name":      str,
            "vm_id":        str,
            "network_name": str,
            "network_id":   str,
            "fixed_ip":     str,
            "floating_ip":  str,
            "description":  str,
        }
    """

    # ------------------------------------------------------------------
    # 1. Connect
    # ------------------------------------------------------------------
    log.info("Connecting to OpenStack ...")
    conn = openstack.connect()
    conn.authorize()
    log.info("Authenticated as '%s'.", conn.auth["username"])

    # ------------------------------------------------------------------
    # 2. Resolve image, flavor, external network
    # ------------------------------------------------------------------
    image = conn.compute.find_image(IMAGE_NAME, ignore_missing=True)
    if image is None:
        raise RuntimeError(f"Image '{IMAGE_NAME}' not found.")
    log.info("Using image '%s' (id=%s).", image.name, image.id)

    flavor = conn.compute.find_flavor(FLAVOR_NAME, ignore_missing=True)
    if flavor is None:
        raise RuntimeError(f"Flavor '{FLAVOR_NAME}' not found.")
    log.info("Using flavor '%s' (id=%s).", flavor.name, flavor.id)

    ext_network = conn.network.find_network(EXTERNAL_NET, ignore_missing=True)
    if ext_network is None:
        raise RuntimeError(f"External network '{EXTERNAL_NET}' not found.")
    log.info("Using external network '%s' (id=%s).", ext_network.name, ext_network.id)

    # ------------------------------------------------------------------
    # 3. Keypair
    # ------------------------------------------------------------------
    keypair = _get_or_create_keypair(conn)

    # ------------------------------------------------------------------
    # 4. Base security group (ICMP + SSH + egress)
    #    Objective 3 will add intra/inter-VN rules on top of this.
    # ------------------------------------------------------------------
    sg = _get_or_create_security_group(conn)

    # ------------------------------------------------------------------
    # 5. Create VMs and assign floating IPs
    # ------------------------------------------------------------------
    results = []

    for defn in VM_DEFS:
        vm_name      = defn["name"]
        network_name = defn["network_name"]
        description  = defn["description"]

        log.info("--- Setting up VM '%s' (%s) ---", vm_name, description)

        network_id = _resolve_network_id(network_name, vn_data)

        try:
            server = _get_or_create_vm(
                conn, vm_name, network_id, image, flavor, keypair, sg,
            )

            floating_ip = _assign_floating_ip(conn, server, ext_network.id)

            # Retrieve the fixed IP
            fixed_ip = None
            for _, addrs in server.addresses.items():
                for addr in addrs:
                    if addr.get("OS-EXT-IPS:type") == "fixed":
                        fixed_ip = addr["addr"]
                        break

        except Exception as exc:
            log.error("Failed to set up VM '%s': %s", vm_name, exc)
            raise

        results.append({
            "vm_name":      server.name,
            "vm_id":        server.id,
            "network_name": network_name,
            "network_id":   network_id,
            "fixed_ip":     fixed_ip,
            "floating_ip":  floating_ip,
            "description":  description,
        })

    # ------------------------------------------------------------------
    # 6. Summary
    # ------------------------------------------------------------------
    log.info("=== Objective 2 complete: %d VMs created ===", len(results))
    for r in results:
        log.info(
            "  %-8s  %-35s  fixed=%-18s floating=%s",
            r["vm_name"], r["description"], r["fixed_ip"], r["floating_ip"],
        )

    return results


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    from vn_manager import create_networks
    vn_data = create_networks()
    vms = create_vms(vn_data)
    print("\n--- Payload returned to main.py ---")
    for v in vms:
        print(v)
