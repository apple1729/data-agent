import json
from time import perf_counter


class Recorder:
    """Append every state delta immediately, even if the worker later times out."""

    def __init__(self, file):
        self.file = file
        self.started = perf_counter()
        self.pending = {}
        self.attempts = []
        self.count = 0

    def emit(self, kind, **data):
        self.count += 1
        record = dict(seq=self.count, ms=round((perf_counter()-self.started)*1000, 3),
                      kind=kind, **data)
        self.file.write(json.dumps(record, default=str, ensure_ascii=False) + "\n")
        self.file.flush()

    def event(self, mode, chunk):
        from app.graph.node_names import GraphNode as N
        from app.graph.state import StateKey as K

        if mode == "tasks":
            uid = chunk["id"]
            if "input" in chunk:
                self.pending[uid] = perf_counter()
                self.emit("start", node=chunk["name"], id=uid, inputs=chunk["input"])
            else:
                start = self.pending.pop(uid, None)
                self.emit("end", node=chunk["name"], id=uid, error=chunk.get("error"),
                          duration_ms=round((perf_counter()-start)*1000, 3) if start else None)
        elif mode == "updates":
            for node, change in chunk.items():
                self.emit("update", node=node, output=change)
                if node == N.SQL_GENERATION:
                    self.attempts.append(dict(sql=change.get(K.SQL_GENERATION_RESULT), executed=None))
                elif node == N.SQL_EXECUTION and self.attempts:
                    self.attempts[-1]["executed"] = K.SQL_EXECUTION_RESULT in change
