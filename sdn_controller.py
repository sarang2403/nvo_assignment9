"""
sdn_controller.py
-----------------
Objective 5: Spin up and configure a GoBGP SDN controller as a Docker container.
             Configure its BGP speaker to peer with the FRR router (Objective 4).

GoBGP acts as the SDN controller's BGP speaker, receiving route advertisements
from FRR and managing the BGP routing table.

Dependencies:
    pip install docker
"""

import docker
import logging
import sys
import time
import json

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("sdn_controller")


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

GOBGP_CONTAINER_NAME = "gobgp-sdn-controller"
GOBGP_IMAGE          = "jauderho/gobgp:latest"
GOBGP_IP             = "172.28.0.3"         # Must match bgp_router.py SDN_IP
FRR_IP               = "172.28.0.2"         # Must match bgp_router.py FRR_IP
BGP_NETWORK_NAME     = "bgp-net"

# BGP AS numbers — must mirror bgp_router.py
SDN_AS               = 65002
FRR_AS               = 65001

# GoBGP config written to host and bind-mounted into container
import os
GOBGP_CONFIG_DIR     = os.path.expanduser("~/nvo/gobgp-config")
GOBGP_CONFIG_FILE    = os.path.join(GOBGP_CONFIG_DIR, "gobgp.conf")

BOOT_TIMEOUT         = 30


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _write_gobgp_config():
    """
    Write GoBGP TOML config to host — defines local AS, router-ID,
    and the FRR container as a BGP neighbor.
    """
    os.makedirs(GOBGP_CONFIG_DIR, exist_ok=True)

    config = f"""[global.config]
  as = {SDN_AS}
  router-id = "{GOBGP_IP}"

[[neighbors]]
  [neighbors.config]
    neighbor-address = "{FRR_IP}"
    peer-as = {FRR_AS}
  [neighbors.transport.config]
    passive-mode = true
  [neighbors.timers.config]
    hold-time = 90
    keepalive-interval = 30
  [neighbors.apply-policy.config]
    default-import-policy = "accept-route"
    default-export-policy = "accept-route"
"""

    with open(GOBGP_CONFIG_FILE, "w") as f:
        f.write(config)
    log.info("Written GoBGP config to '%s'.", GOBGP_CONFIG_FILE)


def _pull_image_if_needed(client, image_name):
    """Pull the GoBGP image if not already present locally."""
    try:
        client.images.get(image_name)
        log.info("Image '%s' already present locally.", image_name)
    except docker.errors.ImageNotFound:
        log.info("Pulling image '%s' ...", image_name)
        client.images.pull(image_name)
        log.info("Image '%s' pulled successfully.", image_name)


def _wait_for_gobgp(client, timeout=BOOT_TIMEOUT):
    """
    Poll GoBGP until its daemon is responding to CLI commands.
    """
    log.info("Waiting for GoBGP daemon to start ...")
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            container = client.containers.get(GOBGP_CONTAINER_NAME)
            result = container.exec_run("gobgp neighbor")
            if result.exit_code == 0:
                log.info("GoBGP daemon is up.")
                return True
        except Exception:
            pass
        log.info("  ... GoBGP not ready yet, sleeping 3s ...")
        time.sleep(3)
    log.warning("GoBGP did not confirm up within %ds. Continuing anyway.", timeout)
    return False


def _verify_bgp_peer(client):
    """
    Show BGP neighbor status from GoBGP's perspective.
    Logs the peering state with FRR.
    """
    try:
        container = client.containers.get(GOBGP_CONTAINER_NAME)

        # Show neighbor summary
        result = container.exec_run("gobgp neighbor")
        if result.exit_code == 0:
            log.info("GoBGP neighbor table:\n%s", result.output.decode())
        else:
            log.warning("Could not retrieve neighbor table: %s", result.output.decode())

        # Show routes received from FRR
        result = container.exec_run(f"gobgp neighbor {FRR_IP} adj-in")
        if result.exit_code == 0:
            log.info("Routes received from FRR:\n%s", result.output.decode())

    except Exception as exc:
        log.warning("BGP verification skipped: %s", exc)


# ---------------------------------------------------------------------------
# Public API — called by main.py
# ---------------------------------------------------------------------------

def create_sdn_controller():
    """
    Spin up the GoBGP SDN controller container and configure it to peer
    with the FRR BGP router from Objective 4.

    Returns
    -------
    dict:
        {
            "container_name": str,
            "container_id":   str,
            "gobgp_ip":       str,
            "gobgp_as":       int,
            "frr_ip":         str,
            "frr_as":         int,
        }
    """

    client = docker.from_env()
    log.info("Connected to Docker (version: %s).", client.version()["Version"])

    # ------------------------------------------------------------------
    # 1. Verify bgp-net exists (created by bgp_router.py)
    # ------------------------------------------------------------------
    try:
        network = client.networks.get(BGP_NETWORK_NAME)
        log.info("Docker network '%s' found. Reusing.", BGP_NETWORK_NAME)
    except docker.errors.NotFound:
        raise RuntimeError(
            f"Docker network '{BGP_NETWORK_NAME}' not found. "
            "Run bgp_router.py first."
        )

    # ------------------------------------------------------------------
    # 2. Write GoBGP config
    # ------------------------------------------------------------------
    _write_gobgp_config()

    # ------------------------------------------------------------------
    # 3. Pull image if needed
    # ------------------------------------------------------------------
    _pull_image_if_needed(client, GOBGP_IMAGE)

    # ------------------------------------------------------------------
    # 4. Check if container already exists
    # ------------------------------------------------------------------
    try:
        existing = client.containers.get(GOBGP_CONTAINER_NAME)
        if existing.status == "running":
            log.info("Container '%s' already running. Reusing.", GOBGP_CONTAINER_NAME)
            _verify_bgp_peer(client)
            return {
                "container_name": GOBGP_CONTAINER_NAME,
                "container_id":   existing.id[:12],
                "gobgp_ip":       GOBGP_IP,
                "gobgp_as":       SDN_AS,
                "frr_ip":         FRR_IP,
                "frr_as":         FRR_AS,
            }
        else:
            log.info("Container '%s' exists but stopped. Removing.", GOBGP_CONTAINER_NAME)
            existing.remove(force=True)
    except docker.errors.NotFound:
        pass

    # ------------------------------------------------------------------
    # 5. Run GoBGP container
    # ------------------------------------------------------------------
    log.info("Starting GoBGP container '%s' ...", GOBGP_CONTAINER_NAME)

    container = client.containers.run(
        image=GOBGP_IMAGE,
        name=GOBGP_CONTAINER_NAME,
        detach=True,
        network=BGP_NETWORK_NAME,
        hostname=GOBGP_CONTAINER_NAME,
        volumes={
            GOBGP_CONFIG_DIR: {
                "bind": "/etc/gobgp",
                "mode": "rw",
            }
        },
        command="gobgpd -f /etc/gobgp/gobgp.conf --log-level=debug",
    )

    # Assign static IP
    network.disconnect(container)
    network.connect(container, ipv4_address=GOBGP_IP)

    log.info(
        "GoBGP container '%s' started (id=%s) with IP %s.",
        GOBGP_CONTAINER_NAME, container.id[:12], GOBGP_IP,
    )

    # ------------------------------------------------------------------
    # 6. Wait for GoBGP to be ready
    # ------------------------------------------------------------------
    _wait_for_gobgp(client)

    # ------------------------------------------------------------------
    # 7. Verify BGP peering with FRR
    # ------------------------------------------------------------------
    _verify_bgp_peer(client)

    log.info("=== Objective 5 complete: GoBGP SDN controller running ===")
    log.info("  Container : %s", GOBGP_CONTAINER_NAME)
    log.info("  GoBGP IP  : %s (AS %d)", GOBGP_IP, SDN_AS)
    log.info("  Peer IP   : %s (AS %d)", FRR_IP, FRR_AS)

    return {
        "container_name": GOBGP_CONTAINER_NAME,
        "container_id":   container.id[:12],
        "gobgp_ip":       GOBGP_IP,
        "gobgp_as":       SDN_AS,
        "frr_ip":         FRR_IP,
        "frr_as":         FRR_AS,
    }


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    result = create_sdn_controller()
    print("\n--- Payload returned to main.py ---")
    print(result)
