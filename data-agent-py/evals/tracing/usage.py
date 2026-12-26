"""Instrument the SDK only in the live worker. Never record requests or credentials."""
from unittest.mock import patch


def raw_reply(response):
    """What the model really said. Nodes keep only the parsed part, so a bad reply leaves no other trace."""
    choices = getattr(response, "choices", None)
    if not choices:
        return {}
    details = getattr(getattr(response, "usage", None), "completion_tokens_details", None)
    return dict(reply=getattr(choices[0].message, "content", None), finish_reason=choices[0].finish_reason,
                reasoning_tokens=getattr(details, "reasoning_tokens", None))


def instrument(stack, endpoint, category, trace):
    original = endpoint.create

    def counted(*args, **kwargs):
        response = None
        try:
            response = original(*args, **kwargs)
            return response
        finally:
            usage = getattr(response, "usage", None)
            trace.emit("model_call", category=category, model=kwargs.get("model"),
                       response_model=getattr(response, "model", None),
                       success=response is not None,
                       input_tokens=getattr(usage, "prompt_tokens", None),
                       output_tokens=getattr(usage, "completion_tokens", None),
                       **raw_reply(response))

    stack.enter_context(patch.object(endpoint, "create", counted))


def observe(stack, trace):
    from app.llm import client
    from app.retrieval import embeddings

    instrument(stack, client._get_client().chat.completions, "chat", trace)
    instrument(stack, embeddings._get_client().embeddings, "embedding", trace)
    trace.emit("usage_enabled")


def capture_names(values, database_id, trace):
    """Persist names alongside UUID-based retrieval results for offline replay."""
    from app.db.session import engine

    if "TABLE_SCHEME" not in values or "COLUMN_SCHEME" not in values:
        return
    with engine.connect() as conn:
        rows = conn.exec_driver_sql(
            "SELECT t.id::text,t.name,c.id::text,c.name FROM db_table t "
            "LEFT JOIN db_column c ON t.id=c.table_id WHERE t.database_id=%s",
            (database_id,)).all()
    tables = {tid: t for tid,t,_,_ in rows}
    columns = {cid: t+"."+c for _,t,cid,c in rows if c}
    trace.emit("retrieval",
               tables=[tables.get(d["metadata"]["tableId"]) for d in values["TABLE_SCHEME"]],
               columns=[columns.get(d["metadata"]["columnId"]) for d in values["COLUMN_SCHEME"]])


def usage(events):
    if not any(e["kind"] == "usage_enabled" for e in events):
        return None
    calls = [e for e in events if e["kind"] == "model_call"]
    result = {}
    for category in ("chat","embedding"):
        group = [e for e in calls if e["category"] == category]
        result[category+"_calls"] = len(group)
        for key in ("input_tokens", "output_tokens") if category=="chat" else ("input_tokens",):
            values = [e.get(key) for e in group]
            result[category+"_"+key] = sum(values) if all(x is not None for x in values) else None
    return result
