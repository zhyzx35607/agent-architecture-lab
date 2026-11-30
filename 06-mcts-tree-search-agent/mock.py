"""A small deterministic route-planning problem with a blocked bridge."""

from dataclasses import dataclass, field


@dataclass
class RouteProblem:
    edges: dict = field(default_factory=lambda: {
        "garden": {"a bridge": "bridge", "b meadow": "meadow", "c orchard": "orchard", "d pond": "pond"},
        "meadow": {"back to garden": "garden", "walk": "knoll"},
        "orchard": {"walk": "lookout"},
        "pond": {"walk": "grove"},
    })
    values: dict = field(default_factory=lambda: {"knoll": 0.4, "lookout": 1.0, "grove": 0.65})
    blocked: frozenset[tuple[str, str, str]] = frozenset({("garden", "a bridge", "bridge")})

    def actions(self, state: str) -> dict[str, str]:
        return self.edges.get(state, {})

    def verify(self, source: str, action: str, target: str) -> bool:
        return (source, action, target) not in self.blocked

    def reward(self, state: str) -> float:
        return self.values.get(state, 0.0)
