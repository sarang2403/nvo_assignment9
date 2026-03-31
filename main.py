"""
main.py
-------
Network Virtualization Assignment
Orchestrates all 5 objectives by importing and calling each module in order.

Usage:
    source /opt/stack/devstack/openrc admin admin
    python3 main.py
"""

from vn_manager import create_networks
from vm_manager import create_vms
from security_manager import configure_security
from bgp_router import create_bgp_router
from sdn_controller import create_sdn_controller


def main():
    print("\n" + "="*60)
    print("  NETWORK VIRTUALIZATION ASSIGNMENT")
    print("="*60)

    print("\n=== Objective 1: Creating Virtual Networks ===")
    vn_data = create_networks()

    print("\n=== Objective 2: Creating Virtual Machines ===")
    vm_data = create_vms(vn_data)

    print("\n=== Objective 3: Configuring Security Groups & Port Security ===")
    configure_security(vn_data, vm_data)

    print("\n=== Objective 4: Spinning up FRR BGP Router Container ===")
    bgp_data = create_bgp_router()

    print("\n=== Objective 5: Spinning up GoBGP SDN Controller Container ===")
    sdn_data = create_sdn_controller()

    print("\n" + "="*60)
    print("  ALL OBJECTIVES COMPLETE")
    print("="*60)

    print("\n--- Virtual Networks ---")
    for vn in vn_data:
        print(f"  {vn['network_name']:<20} cidr={vn['cidr']:<20} router={vn['router_name']}")

    print("\n--- Virtual Machines ---")
    for vm in vm_data:
        print(f"  {vm['vm_name']:<8} fixed={vm['fixed_ip']:<18} floating={vm['floating_ip']:<16} ({vm['description']})")

    print("\n--- BGP Router (Objective 4) ---")
    print(f"  Container : {bgp_data['container_name']}")
    print(f"  FRR IP    : {bgp_data['frr_ip']} (AS {bgp_data['frr_as']})")
    print(f"  Peer IP   : {bgp_data['sdn_ip']} (AS {bgp_data['sdn_as']})")

    print("\n--- SDN Controller (Objective 5) ---")
    print(f"  Container : {sdn_data['container_name']}")
    print(f"  GoBGP IP  : {sdn_data['gobgp_ip']} (AS {sdn_data['gobgp_as']})")
    print(f"  Peer IP   : {sdn_data['frr_ip']} (AS {sdn_data['frr_as']})")

    print()


if __name__ == "__main__":
    main()
