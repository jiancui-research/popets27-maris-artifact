"""Instrument actual validation and predicate conversion, excluding log-write time."""
import time
from functools import wraps


def install_timers(record):
    import src.ag2_formal_agent as formal
    import src.action as action
    depths = {}
    def wrap(cls, method, component):
        original = getattr(cls, method)
        @wraps(original)
        def measured(self, *args, **kwargs):
            depth = depths.get(component, 0)
            depths[component] = depth + 1
            begin = time.perf_counter()
            try:
                return original(self, *args, **kwargs)
            finally:
                seconds = time.perf_counter() - begin
                depths[component] = depth
                if depth == 0:
                    record("component_timing", component=component,
                           method=f"{cls.__name__}.{method}", seconds=seconds)
        setattr(cls, method, measured)
    for cls, methods in ((formal.FormatChecker, ("validate",)),
                         (formal.BuiltInReferenceMonitor, ("validate_send_info_fields", "validate_argument_types")),
                         (formal.AG2FormalAgent, ("_validate_tool_result",))):
        for method in methods:
            wrap(cls, method, "schema_validation")
    for module in (formal, action):
        for name in ("SendInfoAction", "ToolCallAction", "TaskCompleteAction"):
            wrap(getattr(module, name), "to_mfotl", "predicate_serialization")
