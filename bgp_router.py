"""
bgp_router.py
-------------
Objective 4: Spin up and configure a Quagga/FRR BGP router as a Docker container.
             Configure it to peer with the SDN controller (Objective 5).

Dependencies:
    pip install docker
"""

import docker
import logging
import sys
import time
import os

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("bgp_router")


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

FRR_CONTAINER_NAME  = "frr-bgp-router"
FRR_IMAGE           = "frrouting/frr:latest"
FRR_IP              = "172.28.0.2"
SDN_IP              = "172.28.0.3"         # Must match sdn_controller.py
BGP_NETWORK_NAME    = "bgp-net"
BGP_SUBNET          = "172.28.0.0/24"
BGP_GATEWAY         = "172.28.0.1"

# BGP AS numbers
FRR_AS              = 65001
SDN_AS              = 65002

# Networks to advertise to the SDN controller (our VN CIDRs from Obj 1)
ADVERTISED_NETWORKS = [
    "192.168.10.0/24",
    "192.168.20.0/24",
]

# Where to write the FRR config on the host before mounting it
FRR_CONFIG_DIR      = os.path.expanduser("~/nvo/frr-config")
FRR_CONFIG_FILE     = os.path.join(FRR_CONFIG_DIR, "frr.conf")
FRR_DAEMONS_FILE    = os.path.join(FRR_CONFIG_DIR, "daemons")


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _get_or_create_docker_network(client):
    """
    Create the shared Docker bridge network for BGP peering,
    or return it if it already exists.
    """
    existing = None
    for net in client.networks.list():
        if net.name == BGP_NETWORK_NAME:
            existing = net
            break

    if existing:
        log.info("Docker network '%s' already exists. Reusing.", BGP_NETWORK_NAME)
        return existing

    network = client.networks.create(
        name=BGP_NETWORK_NAME,
        driver="bridge",
        ipam=docker.types.IPAMConfig(
            pool_configs=[
                docker.types.IPAMPool(
                    subnet=BGP_SUBNET,
                    gateway=BGP_GATEWAY,
                )
            ]
        ),
        check_duplicate=True,
    )
    log.info("Created Docker network '%s' (%s).", BGP_NETWORK_NAME, BGP_SUBNET)
    return network


def _write_frr_config():
    """
    Write the FRR daemon config files to the host, which will be
    bind-mounted into the container.
    """
    os.makedirs(FRR_CONFIG_DIR, exist_ok=True)

    # daemons file — tells FRR which daemons to start
    daemons_content = """\
zebra=yes
bgpd=yes
ospfd=no
ospf6d=no
ripd=no
ripngd=no
isisd=no
pimd=no
ldpd=no
nhrpd=no
eigrpd=no
babeld=no
sharpd=no
staticd=yes
pbrd=no
bfdd=no
fabricd=no
vrrpd=no
"""

    # frr.conf — BGP configuration
    network_stanzas = "\n".join(
        [f"  network {net}" for net in ADVERTISED_NETWORKS]
    )

    frr_conf_content = f"""\
frr version 8.0
frr defaults traditional
hostname {FRR_CONTAINER_NAME}
log syslog informational
no ipv6 forwarding
!
router bgp {FRR_AS}
 bgp router-id {FRR_IP}
 no bgp ebgp-requires-policy
 neighbor {SDN_IP} remote-as {SDN_AS}
 neighbor {SDN_IP} description SDN-Controller
 !
 address-family ipv4 unicast
{network_stanzas}
  neighbor {SDN_IP} activate
 exit-address-family
!
line vty
!
"""

    with open(FRR_DAEMONS_FILE, "w") as f:
        f.write(daemons_content)
    log.info("Written daemons config to '%s'.", FRR_DAEMONS_FILE)

    with open(FRR_CONFIG_FILE, "w") as f:
        f.write(frr_conf_content)
    log.info("Written FRR BGP config to '%s'.", FRR_CONFIG_FILE)


def _pull_image_if_needed(client, image_name):
    """Pull the FRR image if not already present locally."""
    try:
        client.images.get(image_name)
        log.info("Image '%s' already present locally.", image_name)
    except docker.errors.ImageNotFound:
        log.info("Pulling image '%s' ... (this may take a minute)", image_name)
        client.images.pull(image_name)
        log.info("Image '%s' pulled successfully.", image_name)


def _wait_for_bgp(client, container_name, timeout=30):
    """Wait until BGP daemon is running inside the container."""
    log.info("Waiting for FRR BGP daemon to start ...")
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            container = client.containers.get(container_name)
            result = container.exec_run("vtysh -c 'show bgp summary'")
            if result.exit_code == 0:
                log.info("FRR BGP daemon is up.")
                return True
        except Exception:
            pass
        time.sleep(3)
    log.warning("BGP daemon did not confirm up within %ds. Continuing anyway.", timeout)
    return False


# ---------------------------------------------------------------------------
# Public API — called by main.py
# ---------------------------------------------------------------------------

def create_bgp_router():
    """
    Spin up the FRR BGP router container and configure it to peer
    with the SDN controller.

    Returns
    -------
    dict:
        {
            "container_name": str,
            "container_id":   str,
            "frr_ip":         str,
            "frr_as":         int,
            "sdn_ip":         str,
            "sdn_as":         int,
        }
    """

    client = docker.from_env()
    log.info("Connected to Docker (version: %s).", client.version()["Version"])

    # ------------------------------------------------------------------
    # 1. Create shared Docker network (used by both Obj 4 and Obj 5)
    # ------------------------------------------------------------------
    _get_or_create_docker_network(client)

    # ------------------------------------------------------------------
    # 2. Write FRR config files to host
    # ------------------------------------------------------------------
    _write_frr_config()

    # ------------------------------------------------------------------
    # 3. Pull FRR image if needed
    # ------------------------------------------------------------------
    _pull_image_if_needed(client, FRR_IMAGE)

    # ------------------------------------------------------------------
    # 4. Check if container already exists
    # ------------------------------------------------------------------
    try:
        existing = client.containers.get(FRR_CONTAINER_NAME)
        if existing.status == "running":
            log.info("Container '%s' already running. Reusing.", FRR_CONTAINER_NAME)
            return {
                "container_name": FRR_CONTAINER_NAME,
                "container_id":   existing.id[:12],
                "frr_ip":         FRR_IP,
                "frr_as":         FRR_AS,
                "sdn_ip":         SDN_IP,
                "sdn_as":         SDN_AS,
            }
        else:
            log.info("Container '%s' exists but is stopped. Removing.", FRR_CONTAINER_NAME)
            existing.remove(force=True)
    except docker.errors.NotFound:
        pass

    # ------------------------------------------------------------------
    # 5. Run the FRR container
    # ------------------------------------------------------------------
    log.info("Starting FRR container '%s' ...", FRR_CONTAINER_NAME)

    container = client.containers.run(
        image=FRR_IMAGE,
        name=FRR_CONTAINER_NAME,
        detach=True,
        privileged=True,                        # needed for routing/netlink
        network=BGP_NETWORK_NAME,
        hostname=FRR_CONTAINER_NAME,
        volumes={
            FRR_CONFIG_DIR: {
                "bind": "/etc/frr",
                "mode": "rw",
            }
        },
        cap_add=["NET_ADMIN", "SYS_ADMIN"],
    )

    # Assign static IP to the container on bgp-net
    network = client.networks.get(BGP_NETWORK_NAME)
    network.disconnect(container)
    network.connect(container, ipv4_address=FRR_IP)

    log.info(
        "FRR container '%s' started (id=%s) with IP %s.",
        FRR_CONTAINER_NAME, container.id[:12], FRR_IP,
    )

    # ------------------------------------------------------------------
    # 6. Wait for BGP daemon
    # ------------------------------------------------------------------
    _wait_for_bgp(client, FRR_CONTAINER_NAME)

    log.info("=== Objective 4 complete: FRR BGP router running ===")
    log.info("  Container : %s", FRR_CONTAINER_NAME)
    log.info("  FRR IP    : %s (AS %d)", FRR_IP, FRR_AS)
    log.info("  Peer IP   : %s (AS %d)", SDN_IP, SDN_AS)
    log.info("  Advertising: %s", ", ".join(ADVERTISED_NETWORKS))

    return {
        "container_name": FRR_CONTAINER_NAME,
        "container_id":   container.id[:12],
        "frr_ip":         FRR_IP,
        "frr_as":         FRR_AS,
        "sdn_ip":         SDN_IP,
        "sdn_as":         SDN_AS,
    }


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    result = create_bgp_router()
    print("\n--- Payload returned to main.py ---")
    print(result)
