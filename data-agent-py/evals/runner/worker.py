import asyncio
import json
import sys
import traceback
from pathlib import Path

from evals.adapters.langgraph import execute


def main():
    job = json.loads(sys.stdin.buffer.read())
    folder = Path(job["folder"])
    with (folder / "trace.jsonl").open("x", encoding="utf8") as trace:
        try:
            result = asyncio.run(execute(job["inputs"], Path(job["path"]), job["mode"],
                                         job["approval"], job["iterations"], trace))
        except Exception as exc:
            traceback.print_exc()
            result = {"status": "worker_error", "error_type": type(exc).__name__}
    (folder / "execution.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf8")


if __name__ == "__main__":
    main()
