"""Use only in a fresh evaluation worker, before importing any app modules."""
import os
import sys


def evaluation_database():
    return "data_agent_eval_clean" if os.getenv("EVAL_CLEAN_KB") == "1" else "data_agent_eval"


def compile_eval_graph():
    """Fail closed before loading the real graph; never change a running server."""
    if "app.settings" in sys.modules or "app.db.session" in sys.modules:
        raise RuntimeError("start a fresh evaluation worker before importing app.settings")
    target = evaluation_database()
    os.environ["PG_DATABASE"] = target
    from app.db.session import engine
    from app.graph.builder import compile_graph

    with engine.connect() as conn:
        name = conn.exec_driver_sql("SELECT current_database()").scalar_one()
        if name != target:
            raise RuntimeError("refusing to evaluate against a non-evaluation database")
    from app.retrieval.vector_store import ensure_index
    ensure_index()
    return compile_graph()


if __name__ == "__main__":
    compile_eval_graph()
    print(f"Graph compiled against {evaluation_database()}; no task executed.")
