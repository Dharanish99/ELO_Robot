from __future__ import annotations

from collections import defaultdict
import threading


class CapabilityRegistry:
    """Reference-counted capability leases with dependency and shutdown grace."""

    def __init__(self, dependencies: dict[str, tuple[str, ...] | list[str]] | None = None,
                 grace_s: float = 20.0) -> None:
        self.dependencies = {key: tuple(values) for key, values in (dependencies or {}).items()}
        self.grace_s = max(0.0, float(grace_s))
        self._lock = threading.RLock()
        self._leases: dict[tuple[str, str], tuple[str, ...]] = {}
        self._counts: dict[str, int] = defaultdict(int)
        self._shutdown_at: dict[str, float] = {}
        self._check_cycles()

    def _check_cycles(self) -> None:
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(name: str) -> None:
            if name in visiting:
                raise ValueError(f"capability dependency cycle includes {name}")
            if name in visited:
                return
            visiting.add(name)
            for dep in self.dependencies.get(name, ()):
                visit(dep)
            visiting.remove(name)
            visited.add(name)

        for name in self.dependencies:
            visit(name)

    def _closure(self, capability: str) -> tuple[str, ...]:
        ordered: list[str] = []
        seen: set[str] = set()

        def visit(name: str) -> None:
            if name in seen:
                return
            seen.add(name)
            for dependency in self.dependencies.get(name, ()):
                visit(dependency)
            ordered.append(name)

        visit(capability)
        return tuple(ordered)

    def acquire(self, capability: str, owner: str, now: float) -> tuple[str, ...]:
        capability = str(capability).strip()
        owner = str(owner).strip()
        if not capability or not owner:
            raise ValueError("capability and owner must be non-empty")
        key = (capability, owner)
        with self._lock:
            if key in self._leases:
                # Acquiring again renews any pending shutdown without adding a duplicate ref.
                resources = self._leases[key]
                for resource in resources:
                    self._shutdown_at.pop(resource, None)
                return ()
            resources = self._closure(capability)
            started = []
            for resource in resources:
                if self._counts[resource] == 0:
                    started.append(resource)
                self._counts[resource] += 1
                self._shutdown_at.pop(resource, None)
            self._leases[key] = resources
            return tuple(started)

    def release(self, capability: str, owner: str, now: float) -> tuple[str, ...]:
        key = (str(capability).strip(), str(owner).strip())
        timestamp = float(now)
        with self._lock:
            resources = self._leases.pop(key, None)
            if resources is None:
                return ()
            scheduled = []
            for resource in resources:
                self._counts[resource] = max(0, self._counts[resource] - 1)
                if self._counts[resource] == 0:
                    self._shutdown_at[resource] = timestamp + self.grace_s
                    scheduled.append(resource)
            return tuple(scheduled)

    def expire(self, now: float) -> tuple[str, ...]:
        timestamp = float(now)
        with self._lock:
            due = [name for name, deadline in self._shutdown_at.items()
                   if deadline <= timestamp and self._counts[name] == 0]
            for name in due:
                self._shutdown_at.pop(name, None)
            # Stop requested capabilities before their shared dependencies.
            return tuple(sorted(due, key=lambda name: (-len(self._closure(name)), name)))

    def is_active(self, capability: str) -> bool:
        with self._lock:
            return self._counts[str(capability)] > 0 or str(capability) in self._shutdown_at

    def is_requested(self, capability: str) -> bool:
        """True only while an owner holds a lease; unlike is_active this excludes shutdown grace."""
        with self._lock:
            return self._counts[str(capability)] > 0

    def reference_count(self, capability: str) -> int:
        with self._lock:
            return self._counts[str(capability)]

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            names = set(self._counts) | set(self._shutdown_at)
            return {
                name: {"references": self._counts[name], "shutdown_at": self._shutdown_at.get(name)}
                for name in sorted(names)
            }
