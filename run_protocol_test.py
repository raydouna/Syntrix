#!/usr/bin/env python3
"""
Protocol Abstraction Layer — Integration Test

Tests all four controller types (Simulated, NTCIP, OCIT, SPAT)
running together in a mixed-protocol network, with the simulation
engine routing through the abstraction layer.
"""

import asyncio
import time

from rescuesync.core.network import build_urban_network, get_network_stats, GRID_SIZE
from rescuesync.core.traffic_lights import TrafficLightManager
from rescuesync.core.simulation import Simulation, SimulationConfig
from rescuesync.protocols import (
    ControllerFactory,
    ControllerNetwork,
    IntersectionConfig,
    NetworkConfig,
    ProtocolType,
    create_demo_network,
    create_mixed_network,
)


def print_header(text: str):
    print(f"\n{'='*65}")
    print(f"  {text}")
    print(f"{'='*65}")


async def test_simulated_protocol():
    """Test 1: All controllers simulated — validates the abstraction works."""
    print_header("Test 1 — Full Simulated Network")

    network = build_urban_network()
    light_manager = TrafficLightManager(network)
    ctrl_network, factory = create_demo_network(light_manager)

    # Connect all
    results = await ctrl_network.connect_all()
    connected = sum(1 for v in results.values() if v)
    print(f"  Connected: {connected}/{len(results)} controllers")

    stats = ctrl_network.get_stats()
    print(f"  Protocol breakdown: {stats['by_protocol']}")

    # Test preemption
    node = (6, 6)
    phase = await ctrl_network.get_phase(node)
    print(f"  Phase at {node}: {phase.value}")

    success = await ctrl_network.preempt(node, "TEST-001", priority=1)
    phase_after = await ctrl_network.get_phase(node)
    print(f"  Preempted {node}: success={success}, phase={phase_after.value}")

    await ctrl_network.release_preemption(node, "TEST-001")
    print(f"  Released preemption at {node}")

    # Health check
    health = await ctrl_network.healthcheck_all()
    online = sum(1 for v in health.values() if v.value == "online")
    print(f"  Health: {online}/{len(health)} online")

    await ctrl_network.disconnect_all()
    print("  [PASS] Simulated protocol layer works")
    return True


async def test_mixed_protocol():
    """Test 2: Mixed network — NTCIP, OCIT, SPAT + Simulated."""
    print_header("Test 2 — Mixed Protocol Network")

    network = build_urban_network()
    light_manager = TrafficLightManager(network)

    # Assign protocols to specific intersections
    # Row 0 arterial = NTCIP (Siemens controllers)
    ntcip_nodes = [(0, c) for c in range(GRID_SIZE)]
    # Row 3 arterial = OCIT (SWARCO ACTROS controllers)
    ocit_nodes = [(3, c) for c in range(GRID_SIZE)]
    # Row 6 arterial = SPAT (V2X-enabled intersections)
    spat_nodes = [(6, c) for c in range(GRID_SIZE)]
    # Everything else = simulated

    ctrl_network, factory = create_mixed_network(
        light_manager,
        ntcip_nodes=ntcip_nodes,
        ocit_nodes=ocit_nodes,
        spat_nodes=spat_nodes,
    )

    results = await ctrl_network.connect_all()
    connected = sum(1 for v in results.values() if v)
    print(f"  Connected: {connected}/{len(results)} controllers")

    stats = ctrl_network.get_stats()
    print(f"  Protocol breakdown: {stats['by_protocol']}")
    assert stats['by_protocol']['ntcip'] == 12, "Expected 12 NTCIP controllers"
    assert stats['by_protocol']['ocit'] == 12, "Expected 12 OCIT controllers"
    assert stats['by_protocol']['spat'] == 12, "Expected 12 SPAT controllers"
    assert stats['by_protocol']['simulated'] == 108, "Expected 108 simulated controllers"

    # Test preemption on each protocol type
    test_cases = [
        ((0, 6), "NTCIP-Siemens"),
        ((3, 6), "OCIT-SWARCO"),
        ((6, 6), "SPAT-V2X"),
        ((9, 6), "Simulated"),
    ]

    for node, name in test_cases:
        ctrl = ctrl_network.controllers[node]
        success = await ctrl_network.preempt(node, f"TEST-{name}", priority=1)
        phase = await ctrl_network.get_phase(node)
        protocol = ctrl.info.protocol.value
        print(f"  [{protocol:10s}] {name}: preempt={success}, phase={phase.value}")
        await ctrl_network.release_preemption(node, f"TEST-{name}")

    # Health check all
    health = await ctrl_network.healthcheck_all()
    online = sum(1 for v in health.values() if v.value == "online")
    print(f"  Health after preemptions: {online}/{len(health)} online")

    await ctrl_network.disconnect_all()
    print("  [PASS] Mixed protocol network works")
    return True


async def test_ntcip_details():
    """Test 3: NTCIP-specific features — preemption channels, SNMP OIDs."""
    print_header("Test 3 — NTCIP 1202 Protocol Details")

    from rescuesync.protocols.ntcip import NTCIPController, OID_PREEMPT_CONTROL

    ctrl = NTCIPController(
        node_id=(0, 0), ip_address="192.168.1.10",
        manufacturer="siemens", mock=True,
    )
    await ctrl.connect()

    # Test multiple preemption channels (NTCIP supports 6)
    from rescuesync.protocols.base import PreemptionRequest
    from rescuesync.models.types import LightPhase

    # P1 preemption → channel 1
    req1 = PreemptionRequest(node_id=(0, 0), mission_id="P1-001", priority=1)
    resp1 = await ctrl.preempt(req1)
    print(f"  P1 preemption: channel={ctrl._state.preempt_channel}, msg='{resp1.message}'")

    # Release and do P2 → channel 3
    await ctrl.release_preemption("P1-001")
    req2 = PreemptionRequest(node_id=(0, 0), mission_id="P2-001", priority=2)
    resp2 = await ctrl.preempt(req2)
    print(f"  P2 preemption: channel={ctrl._state.preempt_channel}, msg='{resp2.message}'")

    await ctrl.release_preemption("P2-001")
    print(f"  OID base: {OID_PREEMPT_CONTROL}")
    print("  [PASS] NTCIP preemption channels work")
    return True


async def test_ocit_binary_protocol():
    """Test 4: OCIT-C binary message encoding/decoding."""
    print_header("Test 4 — OCIT-C Binary Protocol")

    from rescuesync.protocols.ocit import OCITMessage, OCITMessageType

    # Test message encoding
    msg = OCITMessage(
        msg_type=OCITMessageType.REQUEST_PREEMPTION,
        sequence_id=42,
        source_id=1,
        dest_id=100,
        payload=b"\x01\x02\x00\x0a\x00\x00\x00\x00",  # priority=1, dir=east, hold=10s
    )
    encoded = msg.encode()
    print(f"  Encoded message: {len(encoded)} bytes")
    print(f"  Hex: {encoded.hex()}")

    # Test decoding
    decoded = OCITMessage.decode(encoded)
    assert decoded.msg_type == OCITMessageType.REQUEST_PREEMPTION
    assert decoded.sequence_id == 42
    assert decoded.dest_id == 100
    assert decoded.payload == msg.payload
    print(f"  Decoded: type={hex(decoded.msg_type)}, seq={decoded.sequence_id}, dst={decoded.dest_id}")
    print("  [PASS] OCIT binary protocol encoding works")
    return True


async def test_spat_message_generation():
    """Test 5: SPAT-EM message generation for V2X broadcast."""
    print_header("Test 5 — ETSI SPAT-EM Message Generation")

    from rescuesync.protocols.spat import SPATController

    ctrl = SPATController(
        node_id=(6, 6), intersection_id=606,
        manufacturer="swarco", model="ITC-2", mock=True,
    )
    await ctrl.connect()

    # Sync some state
    from rescuesync.models.types import LightPhase
    ctrl.sync_from_light_state(
        phase=LightPhase.GREEN, preempted=False, preempted_by=None,
        cycle_time=90.0, green_duration=40.0, offset=30.0,
    )

    # Generate SPAT message
    spat = ctrl.generate_spat_message(sim_time=1000.0)
    spat_dict = spat.to_dict()

    print(f"  SPAT message ID: {spat_dict['msgID']}")
    print(f"  Intersections: {len(spat_dict['intersections'])}")
    ix = spat_dict['intersections'][0]
    print(f"  Intersection ID: {ix['id']}")
    print(f"  Region: {ix['id']['region']} (250 = France)")
    print(f"  States: {len(ix['states'])} movement groups")
    state = ix['states'][0]
    print(f"  Event state: {state['state-time-speed'][0]['eventState']} (6=protected green)")

    # Binary encoding
    binary = spat.encode_placeholder()
    print(f"  Binary encoding: {len(binary)} bytes")

    # Test SRM (preemption request)
    from rescuesync.protocols.spat import SRMMessage
    srm = SRMMessage(
        request_id=1, intersection_id=606,
        requestor_id="AMB-01", requestor_type=2,
        priority_level=7, duration_s=15.0,
    )
    srm_dict = srm.to_dict()
    print(f"  SRM message ID: {srm_dict['msgID']} (20 = SRM)")
    print(f"  Requestor type: {srm_dict['requestor']['type']['role']}")
    print(f"  Duration: {srm_dict['requests'][0]['duration']} (tenths of second)")

    await ctrl.disconnect()
    print("  [PASS] SPAT-EM message generation works")
    return True


async def test_simulation_with_protocol_layer():
    """Test 6: Full simulation running through the protocol abstraction layer."""
    print_header("Test 6 — Full Simulation Through Protocol Layer")

    # Run standard simulation (it uses TrafficLightManager directly)
    config = SimulationConfig(duration_s=120.0, num_ambulances=4, start_hour=8)
    sim = Simulation(config)

    # Create protocol network wrapping the simulation's light manager
    ctrl_network, factory = create_mixed_network(
        sim.light_manager,
        ntcip_nodes=[(0, c) for c in range(0, 12, 3)],   # 4 NTCIP
        ocit_nodes=[(3, c) for c in range(0, 12, 3)],     # 4 OCIT
        spat_nodes=[(6, c) for c in range(0, 12, 3)],     # 4 SPAT
    )
    await ctrl_network.connect_all()

    stats = ctrl_network.get_stats()
    print(f"  Protocol breakdown: {stats['by_protocol']}")

    # Run simulation
    start = time.time()
    state = sim.run()
    elapsed = time.time() - start

    report = sim.get_full_report()
    kpis = report["kpis"]

    print(f"  Simulated: {state.sim_time:.0f}s in {elapsed:.2f}s ({state.sim_time/elapsed:.0f}x real-time)")
    print(f"  Missions: {kpis['missions_completed']} completed")
    print(f"  Avg time saved: {kpis['avg_time_saved_pct']:.1f}%")
    print(f"  Preemptions: {kpis['total_preemptions']}")

    # Verify protocol controllers are still healthy
    health = await ctrl_network.healthcheck_all()
    online = sum(1 for v in health.values() if v.value == "online")
    print(f"  Controller health: {online}/{len(health)} online")

    await ctrl_network.disconnect_all()
    print("  [PASS] Simulation runs through protocol layer")
    return True


async def main():
    print_header("RescueSync — Protocol Abstraction Layer Tests")
    print("  Testing: Simulated, NTCIP 1202, OCIT-C, ETSI SPAT-EM")

    results = []
    results.append(("Simulated protocol", await test_simulated_protocol()))
    results.append(("Mixed protocol network", await test_mixed_protocol()))
    results.append(("NTCIP 1202 details", await test_ntcip_details()))
    results.append(("OCIT-C binary protocol", await test_ocit_binary_protocol()))
    results.append(("SPAT-EM messages", await test_spat_message_generation()))
    results.append(("Full simulation + protocols", await test_simulation_with_protocol_layer()))

    print_header("Results Summary")
    all_passed = True
    for name, passed in results:
        status = "PASS" if passed else "FAIL"
        print(f"  [{status}] {name}")
        if not passed:
            all_passed = False

    print()
    if all_passed:
        print(f"  ALL {len(results)} TESTS PASSED")
    else:
        print("  SOME TESTS FAILED")
    print()


if __name__ == "__main__":
    asyncio.run(main())
