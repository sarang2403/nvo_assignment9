"""
vn_manager.py
-------------
Objective 1: Automate the creation of multiple Virtual Networks (VNs)
within OpenStack and connect each to the public external network via a router.

Environment (source before running):
    source /opt/stack/devstack/openrc admin admin

Install dependency:
    pip install openstacksdk
"""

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
log = logging.getLogger("vn_manager")


# ---------------------------------------------------------------------------
# Configuration — matched exactly to your DevStack deployment
# ---------------------------------------------------------------------------

# The pre-existing external network confirmed from `openstack network list`
EXTERNAL_NETWORK_NAME = "public"

# Two VNs:
#   vn-tenant-1 → single-tenant VMs (Objective 2a)
#   vn-tenant-2 → multi-tenant VMs  (Objective 2a)
# CIDRs chosen to avoid conflicts with:
#   - public-subnet:  172.24.4.0/24
#   - HOST_IP:        10.224.76.135
NETWORK_DEFS = [
    {
        "network_name": "vn-tenant-1",
        "subnet_name":  "subnet-tenant-1",
        "cidr":         "192.168.10.0/24",
        "gateway_ip":   "192.168.10.1",
        "router_name":  "router-tenant-1",
        "dns_servers":  ["8.8.8.8", "8.8.4.4"],
    },
    {
        "network_name": "vn-tenant-2",
        "subnet_name":  "subnet-tenant-2",
        "cidr":         "192.168.20.0/24",
        "gateway_ip":   "192.168.20.1",
        "router_name":  "router-tenant-2",
        "dns_servers":  ["8.8.8.8", "8.8.4.4"],
    },
]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _get_or_create_network(conn, name):
    """Return existing network by name, or create a new one."""
    existing = conn.network.find_network(name, ignore_missing=True)
    if existing:
        log.info("Network '%s' already exists (id=%s). Reusing.", name, existing.id)
        return existing

    network = conn.network.create_network(
        name=name,
        admin_state_up=True,
        shared=False,
    )
    log.info("Created network '%s' (id=%s).", network.name, network.id)
    return network


def _get_or_create_subnet(conn, subnet_name, network_id, cidr, gateway_ip, dns_servers):
    """Return existing subnet by name, or create it on the given network."""
    existing = conn.network.find_subnet(subnet_name, ignore_missing=True)
    if existing:
        log.info("Subnet '%s' already exists (id=%s). Reusing.", subnet_name, existing.id)
        return existing

    subnet = conn.network.create_subnet(
        name=subnet_name,
        network_id=network_id,
        ip_version=4,
        cidr=cidr,
        gateway_ip=gateway_ip,
        enable_dhcp=True,
        dns_nameservers=dns_servers,
    )
    log.info("Created subnet '%s' cidr=%s (id=%s).", subnet.name, subnet.cidr, subnet.id)
    return subnet


def _get_or_create_router(conn, router_name, external_network_id):
    """
    Return existing router by name, or create one with its external
    gateway pointed at the public network (SNAT enabled for Internet access).
    """
    existing = conn.network.find_router(router_name, ignore_missing=True)
    if existing:
        log.info("Router '%s' already exists (id=%s). Reusing.", router_name, existing.id)
        return existing

    router = conn.network.create_router(
        name=router_name,
        admin_state_up=True,
        external_gateway_info={
            "network_id": external_network_id,
            "enable_snat": True,
        },
    )
    log.info("Created router '%s' (id=%s).", router.name, router.id)
    return router


def _attach_subnet_to_router(conn, router, subnet):
    """
    Attach subnet as an internal interface on the router.
    Safely ignores the error if already attached.
    """
    try:
        conn.network.add_interface_to_router(router, subnet_id=subnet.id)
        log.info(
            "Attached subnet '%s' (%s) to router '%s'.",
            subnet.name, subnet.cidr, router.name,
        )
    except (openstack.exceptions.ConflictException, openstack.exceptions.BadRequestException):
        log.info(
            "Subnet '%s' already attached to router '%s'. Skipping.",
            subnet.name, router.name,
        )


# ---------------------------------------------------------------------------
# Public API — called by main.py
# ---------------------------------------------------------------------------

def create_networks():
    """
    Create all virtual networks, subnets, and routers defined in NETWORK_DEFS,
    and connect each VN to the public external network.

    Reads credentials from OS_* environment variables
    (set by: source /opt/stack/devstack/openrc admin admin).

    Returns
    -------
    list[dict]  — one entry per VN, consumed by vm_manager and security_manager:
        {
            "network_name": str,
            "network_id":   str,
            "subnet_name":  str,
            "subnet_id":    str,
            "cidr":         str,
            "gateway_ip":   str,
            "router_name":  str,
            "router_id":    str,
        }
    """

    # ------------------------------------------------------------------
    # 1. Connect — reads OS_AUTH_URL, OS_USERNAME, OS_PASSWORD, etc.
    #    automatically from environment variables
    # ------------------------------------------------------------------
    log.info("Connecting to OpenStack at %s ...", "http://10.224.76.135/identity")
    try:
        conn = openstack.connect()
        conn.authorize()
        log.info(
            "Authenticated as '%s' on project '%s'.",
            conn.auth["username"],
            conn.auth.get("project_name", "?"),
        )
    except Exception as exc:
        log.error("Authentication failed: %s", exc)
        raise

    # ------------------------------------------------------------------
    # 2. Resolve the external 'public' network
    # ------------------------------------------------------------------
    ext_network = conn.network.find_network(EXTERNAL_NETWORK_NAME, ignore_missing=True)
    if ext_network is None:
        raise RuntimeError(
            f"External network '{EXTERNAL_NETWORK_NAME}' not found. "
            "Ensure you have sourced openrc and DevStack is running."
        )
    log.info(
        "Resolved external network '%s' (id=%s).",
        ext_network.name, ext_network.id,
    )

    # ------------------------------------------------------------------
    # 3. Create each VN, subnet, router, and wire them together
    # ------------------------------------------------------------------
    results = []

    for defn in NETWORK_DEFS:
        net_name    = defn["network_name"]
        subnet_name = defn["subnet_name"]
        cidr        = defn["cidr"]
        gateway_ip  = defn["gateway_ip"]
        router_name = defn["router_name"]
        dns_servers = defn["dns_servers"]

        log.info("--- Setting up VN '%s' (cidr=%s) ---", net_name, cidr)

        try:
            network = _get_or_create_network(conn, net_name)

            subnet = _get_or_create_subnet(
                conn,
                subnet_name=subnet_name,
                network_id=network.id,
                cidr=cidr,
                gateway_ip=gateway_ip,
                dns_servers=dns_servers,
            )

            router = _get_or_create_router(conn, router_name, ext_network.id)

            _attach_subnet_to_router(conn, router, subnet)

        except Exception as exc:
            log.error("Failed to set up VN '%s': %s", net_name, exc)
            raise

        results.append({
            "network_name": network.name,
            "network_id":   network.id,
            "subnet_name":  subnet.name,
            "subnet_id":    subnet.id,
            "cidr":         subnet.cidr,
            "gateway_ip":   subnet.gateway_ip,
            "router_name":  router.name,
            "router_id":    router.id,
        })

    # ------------------------------------------------------------------
    # 4. Summary
    # ------------------------------------------------------------------
    log.info("=== Objective 1 complete: %d VNs created ===", len(results))
    for r in results:
        log.info(
            "  %-20s cidr=%-20s router=%s",
            r["network_name"], r["cidr"], r["router_name"],
        )

    return results


# ---------------------------------------------------------------------------
# Standalone test — run directly to verify before wiring into main.py
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    networks = create_networks()
    print("\n--- Payload returned to main.py ---")
    for n in networks:
        print(n)
