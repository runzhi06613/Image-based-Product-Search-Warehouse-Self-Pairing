"""Run background jobs fairly across batches or conversations."""

from collections import Counter
from concurrent.futures import Future
from heapq import heappop, heappush
from itertools import count
import logging
from threading import Condition, Thread


class AnalysisWorkers:
    def __init__(self, workers, name):
        self.pending = {}
        self.running = Counter()
        self.order = count()
        self.changed = Condition()
        for index in range(workers):
            Thread(target=self._run, name=f"{name}-{index + 1}", daemon=True).start()

    def submit(self, scope, run, *arguments, priority=0):
        result = Future()
        with self.changed:
            group = self.pending.setdefault(scope, [])
            heappush(group, (priority, next(self.order), run, arguments, result))
            self.changed.notify()
        return result

    def _run(self):
        while True:
            with self.changed:
                self.changed.wait_for(lambda: self.pending)
                # Give each waiting group a worker before giving one group a second worker.
                # Move the served group to the back to break ties in arrival order.
                scope = min(self.pending, key=self.running.__getitem__)
                group = self.pending.pop(scope)
                _, _, run, arguments, result = heappop(group)
                if group:
                    self.pending[scope] = group
                self.running[scope] += 1
            try:
                result.set_result(run(*arguments))
            except Exception as error:
                result.set_exception(error)
                logging.exception("Background analysis job failed")
            finally:
                with self.changed:
                    self.running[scope] -= 1
                    if self.running[scope] == 0:
                        del self.running[scope]
