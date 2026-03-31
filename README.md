# Network Virtualization Assignment
**Course:** CSCI 5380  
**Platform:** OpenStack (DevStack) + Docker  
**Language:** Python 3  

---

## Overview

A Python application that automates network virtualization tasks across 5 objectives using OpenStack (DevStack) and Docker. Each objective is implemented as a separate Python module, all orchestrated by `main.py`.

---

## Architecture
```
main.py
├── vn_manager.py       # Objective 1 — Virtual Networks
├── vm_manager.py       # Objective 2 — Virtual Machines
├── security_manager.py # Objective 3 — Security Groups & Port Security
├── bgp_router.py       # Objective 4 — FRR BGP Router (Docker)
└── sdn_controller.py   # Objective 5 — GoBGP SDN Controller (Docker)
```

**OpenStack Environment:**
```
Host IP       : 10.224.76.135
Auth URL      : http://10.224.76.135/identity
External Net  : public (172.24.4.0/24)
Image         : cirros-0.6.3-x86_64-disk
Flavor        : m1.nano
```

**Docker BGP Network:**
```
Network   : bgp-net (172.28.0.0/24)
FRR       : 172.28.0.2 (AS 65001)
GoBGP     : 172.28.0.3 (AS 65002)
```

---

## Prerequisites
```bash
# Activate virtual environment
source ~/nvo/venv/bin/activate

# Load OpenStack credentials
source /opt/stack/devstack/openrc admin admin

# Install dependencies
pip install openstacksdk docker requests
```

---

## Usage
```bash
python3 main.py
```

---

## Objectives

### Objective 1 — Virtual Network Creation (`vn_manager.py`)
Automates the creation of multiple Virtual Networks (VNs) in OpenStack and connects each to the public external network via a dedicated router.

- Creates `vn-tenant-1` (192.168.10.0/24) with `router-tenant-1`
- Creates `vn-tenant-2` (192.168.20.0/24) with `router-tenant-2`
- Each router has SNAT enabled for Internet access
- Fully idempotent — safe to re-run

### Objective 2 — Virtual Machine Creation (`vm_manager.py`)
Automates the creation of VMs covering both single-tenant and multi-tenant scenarios.

| VM   | Network      | Fixed IP        | Floating IP    | Type             |
|------|-------------|-----------------|----------------|------------------|
| vm-1 | vn-tenant-1 | 192.168.10.55   | 172.24.4.154   | Single-tenant A  |
| vm-2 | vn-tenant-1 | 192.168.10.155  | 172.24.4.132   | Single-tenant B  |
| vm-3 | vn-tenant-1 | 192.168.10.210  | 172.24.4.168   | Multi-tenant A   |
| vm-4 | vn-tenant-2 | 192.168.20.81   | 172.24.4.109   | Multi-tenant B   |

- Floating IPs assigned from the `public` pool for host accessibility
- SSH keypair created and saved to `~/nvo/assignment_key.pem`

### Objective 3 — Security Groups & Port Security (`security_manager.py`)
Configures security to allow intra-VN and inter-VN communication.

- Opens all IPv4 ingress and egress on `sg-assignment`
- Disables Neutron port security (anti-spoofing) on all VM ports
- Ensures unrestricted communication within and across VNs

### Objective 4 — FRR BGP Router (`bgp_router.py`)
Spins up a Quagga/FRR BGP router as a Docker container.

- Image: `frrouting/frr:latest`
- Container: `frr-bgp-router` at `172.28.0.2` (AS 65001)
- Advertises VN CIDRs: `192.168.10.0/24`, `192.168.20.0/24`
- Peers with GoBGP SDN controller at `172.28.0.3` (AS 65002)
- Config bind-mounted from `~/nvo/frr-config/`

### Objective 5 — GoBGP SDN Controller (`sdn_controller.py`)
Spins up a GoBGP SDN controller as a Docker container, acting as the BGP speaker that peers with the FRR router.

- Image: `jauderho/gobgp:latest`
- Container: `gobgp-sdn-controller` at `172.28.0.3` (AS 65002)
- Configured to peer with FRR at `172.28.0.2` (AS 65001)
- Config bind-mounted from `~/nvo/gobgp-config/`
- Both containers share the `bgp-net` Docker bridge network

---

## Program Output
```
============================================================
  NETWORK VIRTUALIZATION ASSIGNMENT
============================================================

=== Objective 1: Creating Virtual Networks ===
[INFO] vn_manager: Authenticated as 'admin' on project 'admin'.
[INFO] vn_manager: Resolved external network 'public' (id=18989e37-...).
[INFO] vn_manager: Network 'vn-tenant-1' already exists. Reusing.
[INFO] vn_manager: Network 'vn-tenant-2' already exists. Reusing.
[INFO] vn_manager: === Objective 1 complete: 2 VNs created ===
[INFO] vn_manager:   vn-tenant-1          cidr=192.168.10.0/24      router=router-tenant-1
[INFO] vn_manager:   vn-tenant-2          cidr=192.168.20.0/24      router=router-tenant-2

=== Objective 2: Creating Virtual Machines ===
[INFO] vm_manager: === Objective 2 complete: 4 VMs created ===
[INFO] vm_manager:   vm-1      single-tenant A        fixed=192.168.10.55    floating=172.24.4.154
[INFO] vm_manager:   vm-2      single-tenant B        fixed=192.168.10.155   floating=172.24.4.132
[INFO] vm_manager:   vm-3      multi-tenant A         fixed=192.168.10.210   floating=172.24.4.168
[INFO] vm_manager:   vm-4      multi-tenant B         fixed=192.168.20.81    floating=172.24.4.109

=== Objective 3: Configuring Security Groups & Port Security ===
[INFO] security_manager: Security group 'sg-assignment' is now open for all IPv4 traffic.
[INFO] security_manager: Disabled port security on port ... (VM 'vm-1').
[INFO] security_manager: Disabled port security on port ... (VM 'vm-2').
[INFO] security_manager: Disabled port security on port ... (VM 'vm-3').
[INFO] security_manager: Disabled port security on port ... (VM 'vm-4').
[INFO] security_manager: === Objective 3 complete: all traffic allowed, port security disabled ===

=== Objective 4: Spinning up FRR BGP Router Container ===
[INFO] bgp_router: Container 'frr-bgp-router' already running. Reusing.
[INFO] bgp_router: === Objective 4 complete: FRR BGP router running ===

=== Objective 5: Spinning up GoBGP SDN Controller Container ===
[INFO] sdn_controller: Container 'gobgp-sdn-controller' already running. Reusing.
[INFO] sdn_controller: GoBGP neighbor table:
Peer          AS Up/Down State       |#Received  Accepted
172.28.0.2 65001   Up Established      |        1         1
[INFO] sdn_controller: === Objective 5 complete: GoBGP SDN controller running ===

============================================================
  ALL OBJECTIVES COMPLETE
============================================================

--- Virtual Networks ---
  vn-tenant-1          cidr=192.168.10.0/24      router=router-tenant-1
  vn-tenant-2          cidr=192.168.20.0/24      router=router-tenant-2

--- Virtual Machines ---
  vm-1     fixed=192.168.10.55    floating=172.24.4.154   (single-tenant A)
  vm-2     fixed=192.168.10.155   floating=172.24.4.132   (single-tenant B)
  vm-3     fixed=192.168.10.210   floating=172.24.4.168   (multi-tenant A (vn-tenant-1 side))
  vm-4     fixed=192.168.20.81    floating=172.24.4.109   (multi-tenant B (vn-tenant-2 side))

--- BGP Router (Objective 4) ---
  Container : frr-bgp-router
  FRR IP    : 172.28.0.2 (AS 65001)
  Peer IP   : 172.28.0.3 (AS 65002)

--- SDN Controller (Objective 5) ---
  Container : gobgp-sdn-controller
  GoBGP IP  : 172.28.0.3 (AS 65002)
  Peer IP   : 172.28.0.2 (AS 65001)
```

---

## OpenStack Verification
```
+--------------------------------------+-------------+
| Name        | Subnets                              |
+--------------------------------------+-------------+
| vn-tenant-1 | 192.168.10.0/24                      |
| vn-tenant-2 | 192.168.20.0/24                      |
+--------------------------------------+-------------+

+--------------------------------------+------+--------+------------------------------------------+
| Name | Status | Networks                                                        |
+--------------------------------------+------+--------+------------------------------------------+
| vm-4 | ACTIVE | vn-tenant-2=172.24.4.109, 192.168.20.81  |
| vm-3 | ACTIVE | vn-tenant-1=172.24.4.168, 192.168.10.210 |
| vm-2 | ACTIVE | vn-tenant-1=172.24.4.132, 192.168.10.155 |
| vm-1 | ACTIVE | vn-tenant-1=172.24.4.154, 192.168.10.55  |
+--------------------------------------+------+--------+------------------------------------------+
```

## Docker Verification
```
CONTAINER ID   IMAGE                   STATUS          NAMES
9f1925038cc4   jauderho/gobgp:latest   Up 4 minutes    gobgp-sdn-controller
6a01c154fda2   frrouting/frr:latest    Up 25 minutes   frr-bgp-router
```

---

## File Structure
```
~/nvo/
├── main.py
├── vn_manager.py
├── vm_manager.py
├── security_manager.py
├── bgp_router.py
├── sdn_controller.py
├── frr-config/
│   ├── frr.conf
│   └── daemons
└── gobgp-config/
    └── gobgp.conf
```
