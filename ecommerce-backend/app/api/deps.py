from app.core.logging import request_id_ctx
from app.core.utils import OpContext


def request_context() -> OpContext:
    """Business operations triggered by an API call are correlated by the request id."""
    request_id = request_id_ctx.get()
    return OpContext(correlation_id=request_id) if request_id else OpContext.new()
