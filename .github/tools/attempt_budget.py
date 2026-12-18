"""Whole-job budget. Every callback must enforce its supplied timeout externally."""
from time import monotonic
from math import isfinite


class Attempt:
    def __init__(self, *, total, reserve, cleanup, started, clock=monotonic):
        if not all(isfinite(n) for n in (total, reserve, cleanup, started)) or not 0 < cleanup < reserve < total:
            raise ValueError("invalid attempt budget")
        self.clock, self.deadline = clock, started + total
        self.cutoff, self.cleanup = self.deadline - reserve, cleanup
        self.rows, self.phase = [], "work"

    def _evidence(self, writer):
        # Neither mutation of the returned copy nor a write error can erase work.
        left = int(self.deadline - self.cleanup - self.clock())
        if writer is None:
            return "not-requested"
        if left < 1:
            return "incomplete-budget"
        try:
            writer([dict(row) for row in self.rows], left)
        except Exception:
            return "incomplete-write"
        return "written"

    def run(self, name, cap, launch):
        if self.phase != "work" or not isinstance(name, str) or any(r["lane"] == name for r in self.rows):
            raise ValueError("invalid lane")
        if type(cap) is not int or cap < 1:
            raise ValueError("invalid lane cap")
        if self.clock() + cap > self.cutoff:
            row = {"lane": name, "result": "incomplete-budget"}
        else:
            try:
                value = launch(cap)
            except TimeoutError:
                row = {"lane": name, "result": "incomplete-timeout"}
            except OSError:
                row = {"lane": name, "result": "incomplete-launch"}
            else:
                if type(value) is not int:
                    raise ValueError("launcher must return native exit code")
                row = {"lane": name, "result": "native-exit", "exit": value}
        self.rows.append(row)
        return dict(row)

    def finalize(self, writer, cleanup):
        if self.phase != "work":
            raise ValueError("attempt already finalized")
        self.phase = "finalized"
        evidence = self._evidence(writer)
        left = int(min(self.cleanup, self.deadline - self.clock()))
        if left < 1:
            cleaned = "incomplete-budget"
        else:
            try:
                cleanup(left)
            except Exception:
                cleaned = "incomplete-cleanup"
            else:
                cleaned = "cleaned"
        return {"lanes": [dict(row) for row in self.rows],
                "evidence": evidence, "cleanup": cleaned}
