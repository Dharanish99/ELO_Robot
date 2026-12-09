from __future__ import annotations

import multiprocessing as mp
import queue
import time
import uuid

from .contracts import QUEUE_CAPACITY, make_envelope, validate_envelope
from .workers import worker_main


class ProcessRequestError(RuntimeError):
    pass


class _Node:
    def __init__(self, role: str, context, queue_capacity: int) -> None:
        self.role = role
        self.context = context
        self.queue_capacity = queue_capacity
        self.generation = str(uuid.uuid4())
        self.requests = context.Queue(maxsize=queue_capacity)
        self.responses = context.Queue(maxsize=queue_capacity)
        self.process = context.Process(target=worker_main,
                                       args=(role, self.requests, self.responses, self.generation),
                                       name=f"elo-{role}", daemon=False)

    def start(self, timeout_s: float = 2.0) -> dict:
        self.process.start()
        return self.request("health", timeout_s=timeout_s, message_type="health")

    def request(self, operation: str, payload: dict | None = None, timeout_s: float = 2.0,
                message_type: str = "command") -> dict:
        stamp = time.time()
        envelope = make_envelope(message_type, {"operation": operation, **(payload or {})}, timestamp=stamp)
        try:
            self.requests.put(envelope, timeout=min(0.25, timeout_s))
            response = self.responses.get(timeout=timeout_s)
        except (queue.Full, queue.Empty) as exc:
            raise ProcessRequestError(f"elo-{self.role} request timed out or queue was full") from exc
        validate_envelope(response)
        if response["message_id"] != envelope["message_id"]:
            raise ProcessRequestError("stale or mis-correlated process response")
        if response["type"] == "error":
            raise ProcessRequestError(response["payload"].get("error", "worker error"))
        return response["payload"]

    def shutdown(self, timeout_s: float = 2.0) -> None:
        try:
            if self.process.is_alive():
                envelope = make_envelope("shutdown", {}, timestamp=time.time())
                try:
                    self.requests.put(envelope, timeout=min(0.25, timeout_s))
                    response = self.responses.get(timeout=timeout_s)
                    if response.get("message_id") != envelope["message_id"]:
                        raise ProcessRequestError("stale shutdown response")
                except Exception:
                    self.process.terminate()
                    self.process.join(timeout=1.0)
                self.process.join(timeout=timeout_s)
                if self.process.is_alive():
                    self.process.terminate()
                    self.process.join(timeout=1.0)
            else:
                self.process.join(timeout=0)
        finally:
            for channel in (self.requests, self.responses):
                channel.close()
                channel.join_thread()


class OfflineProcessHarness:
    """Starts replay-only role processes; it cannot acquire HAL devices or motor authority."""

    ROLES = ("vision", "brain", "voice")

    def __init__(self, roles=ROLES, queue_capacity: int = QUEUE_CAPACITY,
                 start_method: str = "spawn", max_restarts: int = 3) -> None:
        self.context = mp.get_context(start_method)
        self.queue_capacity = max(1, int(queue_capacity))
        self.nodes: dict[str, _Node] = {}
        self.roles = tuple(roles)
        self.max_restarts = max(0, int(max_restarts))
        self.restart_counts = {role: 0 for role in self.roles}
        self.degraded_roles: set[str] = set()

    def start(self) -> dict[str, dict]:
        health = {}
        try:
            for role in self.roles:
                self.nodes[role] = _Node(role, self.context, self.queue_capacity)
                health[role] = self.nodes[role].start()
        except Exception:
            self.stop()
            raise
        return health

    def request(self, role: str, operation: str, payload: dict | None = None,
                timeout_s: float = 2.0) -> dict:
        if role not in self.nodes:
            raise KeyError(role)
        if role in self.degraded_roles:
            raise ProcessRequestError(f"elo-{role} is degraded after restart limit")
        return self.nodes[role].request(operation, payload, timeout_s)

    def restart(self, role: str) -> dict:
        if role not in self.nodes:
            raise KeyError(role)
        old = self.nodes.pop(role)
        old.shutdown()
        replacement = _Node(role, self.context, self.queue_capacity)
        self.nodes[role] = replacement
        return replacement.start()

    def watchdog_check(self, timeout_s: float = 0.5) -> dict[str, dict]:
        """Probe each child and restart failed roles up to a bounded session limit."""
        report = {}
        for role in self.roles:
            if role in self.degraded_roles:
                report[role] = {"status": "degraded", "reason": "restart_limit"}
                continue
            node = self.nodes.get(role)
            if node is None:
                report[role] = {"status": "unavailable", "reason": "not_started"}
                continue
            try:
                if not node.process.is_alive():
                    raise ProcessRequestError("worker process exited")
                health = node.request("health", timeout_s=timeout_s, message_type="health")
                report[role] = {"status": "healthy", "health": health}
            except Exception as exc:
                if self.restart_counts.get(role, 0) >= self.max_restarts:
                    self.degraded_roles.add(role)
                    report[role] = {"status": "degraded", "reason": "restart_limit",
                                    "last_error": str(exc)[:256]}
                    continue
                self.restart_counts[role] = self.restart_counts.get(role, 0) + 1
                try:
                    health = self.restart(role)
                    report[role] = {"status": "restarted", "restart_count": self.restart_counts[role],
                                    "health": health}
                except Exception as restart_error:
                    report[role] = {"status": "restart_failed",
                                    "restart_count": self.restart_counts[role],
                                    "last_error": str(restart_error)[:256]}
        return report

    def stop(self) -> None:
        for role, node in tuple(self.nodes.items()):
            try:
                node.shutdown()
            except Exception:
                # Continue releasing every sibling even if one worker failed to stop cleanly.
                try:
                    if node.process.is_alive():
                        node.process.terminate()
                        node.process.join(timeout=1.0)
                except Exception:
                    pass
            finally:
                self.nodes.pop(role, None)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stop()
        return False
