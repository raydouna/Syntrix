"""
Controller factory — config-driven creation of the right controller type.

Design choices:
- Single factory function creates controllers for the entire network
- Config can mix protocols: some intersections NTCIP, others OCIT, etc.
- Default = all simulated (for demos)
- Hardware adapters map manufacturer-specific quirks to standard protocol
- Future: read config from PostgreSQL / Redis for dynamic reconfiguration
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import networkx as nx

from rescuesync.models.types import LightPhase
from rescuesync.protocols.base import (
    ControllerNetwork,
    ProtocolType,
    TrafficController,
)
from rescuesync.protocols.simulated import SimulatedController
from rescuesync.protocols.ntcip import NTCIPController
from rescuesync.protocols.ocit import OCITController
from rescuesync.protocols.spat import SPATController


@dataclass
class IntersectionConfig:
    """Configuration for a single intersection's controller."""
    node_id: tuple[int, int]
    protocol: ProtocolType = ProtocolType.SIMULATED
    ip_address: str = ""
    port: int = 0
    manufacturer: str = ""      # "siemens", "swarco", "yunex"
    model: str = ""
    community: str = "public"   # SNMP community (NTCIP only)
    controller_id: int = 0      # OCIT controller ID


@dataclass
class NetworkConfig:
    """Configuration for the entire controller network."""
    default_protocol: ProtocolType = ProtocolType.SIMULATED
    intersections: dict[tuple[int, int], IntersectionConfig] = field(default_factory=dict)
    mock_hardware: bool = True  # True = don't connect to real hardware

    # Manufacturer-specific defaults
    manufacturer_defaults: dict[str, dict] = field(default_factory=lambda: {
        "siemens": {
            "ntcip_port": 161,
            "ocit_port": 5000,
            "community": "siemens_rw",
        },
        "swarco": {
            "ntcip_port": 161,
            "ocit_port": 5001,
            "community": "swarco_rw",
            "model": "ACTROS",
        },
        "yunex": {
            "ntcip_port": 161,
            "ocit_port": 5002,
            "community": "yunex_rw",
        },
        "lacroix": {
            "ocit_port": 5003,
            "model": "Traffy",
        },
    })


class ControllerFactory:
    """Creates the appropriate controller for each intersection."""

    def __init__(self, config: NetworkConfig, light_manager=None):
        """
        Args:
            config: Network configuration
            light_manager: TrafficLightManager from Module 1 (for simulated mode)
        """
        self.config = config
        self.light_manager = light_manager

    def create_controller(
        self, node_id: tuple[int, int], config: Optional[IntersectionConfig] = None
    ) -> TrafficController:
        """Create a single controller for an intersection."""
        if config is None:
            config = IntersectionConfig(
                node_id=node_id, protocol=self.config.default_protocol
            )

        if config.protocol == ProtocolType.SIMULATED:
            return self._create_simulated(node_id)
        elif config.protocol == ProtocolType.NTCIP:
            return self._create_ntcip(node_id, config)
        elif config.protocol == ProtocolType.OCIT:
            return self._create_ocit(node_id, config)
        elif config.protocol == ProtocolType.SPAT:
            return self._create_spat(node_id, config)
        else:
            raise ValueError(f"Unknown protocol: {config.protocol}")

    def create_network(self, graph: nx.DiGraph) -> ControllerNetwork:
        """Create controllers for every intersection in the network."""
        network = ControllerNetwork()

        for node_id in graph.nodes:
            config = self.config.intersections.get(node_id)
            controller = self.create_controller(node_id, config)
            network.register(controller)

        return network

    def _create_simulated(self, node_id: tuple[int, int]) -> SimulatedController:
        """Create a simulated controller, wrapping the existing light state."""
        if self.light_manager and node_id in self.light_manager.lights:
            light_state = self.light_manager.lights[node_id]
        else:
            from rescuesync.models.types import TrafficLightState
            light_state = TrafficLightState(node_id=node_id)
        return SimulatedController(node_id, light_state)

    def _create_ntcip(self, node_id: tuple[int, int], config: IntersectionConfig) -> NTCIPController:
        mfr_defaults = self.config.manufacturer_defaults.get(config.manufacturer, {})
        return NTCIPController(
            node_id=node_id,
            ip_address=config.ip_address or f"192.168.{node_id[0]}.{node_id[1]}",
            port=config.port or mfr_defaults.get("ntcip_port", 161),
            community=config.community or mfr_defaults.get("community", "public"),
            manufacturer=config.manufacturer,
            mock=self.config.mock_hardware,
        )

    def _create_ocit(self, node_id: tuple[int, int], config: IntersectionConfig) -> OCITController:
        mfr_defaults = self.config.manufacturer_defaults.get(config.manufacturer, {})
        return OCITController(
            node_id=node_id,
            ip_address=config.ip_address or f"10.0.{node_id[0]}.{node_id[1]}",
            port=config.port or mfr_defaults.get("ocit_port", 5000),
            controller_id=config.controller_id or (node_id[0] * 100 + node_id[1]),
            manufacturer=config.manufacturer,
            model=config.model or mfr_defaults.get("model", ""),
            mock=self.config.mock_hardware,
        )

    def _create_spat(self, node_id: tuple[int, int], config: IntersectionConfig) -> SPATController:
        mfr_defaults = self.config.manufacturer_defaults.get(config.manufacturer, {})
        return SPATController(
            node_id=node_id,
            ip_address=config.ip_address or "239.0.0.1",
            port=config.port or 2007,
            intersection_id=config.controller_id or (node_id[0] * 100 + node_id[1]),
            manufacturer=config.manufacturer,
            model=config.model or mfr_defaults.get("model", ""),
            mock=self.config.mock_hardware,
        )


# ── Convenience presets ────────────────────────────────────────────

def create_demo_network(light_manager) -> tuple[ControllerNetwork, ControllerFactory]:
    """Create a fully simulated network for demos."""
    from rescuesync.core.network import build_urban_network
    config = NetworkConfig(default_protocol=ProtocolType.SIMULATED, mock_hardware=True)
    factory = ControllerFactory(config, light_manager)
    graph = light_manager.network
    network = factory.create_network(graph)
    return network, factory


def create_mixed_network(
    light_manager,
    ntcip_nodes: list[tuple[int, int]] | None = None,
    ocit_nodes: list[tuple[int, int]] | None = None,
    spat_nodes: list[tuple[int, int]] | None = None,
) -> tuple[ControllerNetwork, ControllerFactory]:
    """
    Create a mixed-protocol network for testing.

    Specified nodes get their protocol; everything else is simulated.
    """
    config = NetworkConfig(
        default_protocol=ProtocolType.SIMULATED,
        mock_hardware=True,
    )

    for node_id in (ntcip_nodes or []):
        config.intersections[node_id] = IntersectionConfig(
            node_id=node_id, protocol=ProtocolType.NTCIP, manufacturer="siemens"
        )
    for node_id in (ocit_nodes or []):
        config.intersections[node_id] = IntersectionConfig(
            node_id=node_id, protocol=ProtocolType.OCIT, manufacturer="swarco", model="ACTROS"
        )
    for node_id in (spat_nodes or []):
        config.intersections[node_id] = IntersectionConfig(
            node_id=node_id, protocol=ProtocolType.SPAT, manufacturer="swarco", model="ITC-2"
        )

    factory = ControllerFactory(config, light_manager)
    graph = light_manager.network
    network = factory.create_network(graph)
    return network, factory
