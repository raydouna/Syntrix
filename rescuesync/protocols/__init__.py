"""
Protocol Abstraction Layer — unified interface for all traffic controller protocols.

Usage:
    from rescuesync.protocols import ControllerFactory, NetworkConfig, ProtocolType

    # All simulated (demo mode)
    config = NetworkConfig(default_protocol=ProtocolType.SIMULATED)
    factory = ControllerFactory(config, light_manager)
    network = factory.create_network(graph)

    # Mixed (some real, some simulated)
    config.intersections[(3,3)] = IntersectionConfig(
        node_id=(3,3), protocol=ProtocolType.NTCIP,
        ip_address="192.168.1.10", manufacturer="siemens"
    )
"""

from rescuesync.protocols.base import (
    ControllerInfo,
    ControllerNetwork,
    ControllerStatus,
    PhaseStatus,
    PreemptionRequest,
    PreemptionResponse,
    ProtocolType,
    TrafficController,
)
from rescuesync.protocols.factory import (
    ControllerFactory,
    IntersectionConfig,
    NetworkConfig,
    create_demo_network,
    create_mixed_network,
)
from rescuesync.protocols.simulated import SimulatedController
from rescuesync.protocols.ntcip import NTCIPController
from rescuesync.protocols.ocit import OCITController
from rescuesync.protocols.spat import SPATController

__all__ = [
    "ControllerFactory",
    "ControllerInfo",
    "ControllerNetwork",
    "ControllerStatus",
    "IntersectionConfig",
    "NetworkConfig",
    "NTCIPController",
    "OCITController",
    "PhaseStatus",
    "PreemptionRequest",
    "PreemptionResponse",
    "ProtocolType",
    "SPATController",
    "SimulatedController",
    "TrafficController",
    "create_demo_network",
    "create_mixed_network",
]
