from lcode.tools.base import ToolEffect
from lcode.tools.scheduler import ToolCallPlan, ToolScheduler


def test_readonly_calls_batch_until_first_side_effect() -> None:
    scheduler = ToolScheduler()
    scheduler.add(ToolCallPlan(call_id="1", tool_name="read", effect=ToolEffect.READONLY, args={}))
    scheduler.add(ToolCallPlan(call_id="2", tool_name="grep", effect=ToolEffect.READONLY, args={}))
    scheduler.add(ToolCallPlan(call_id="3", tool_name="write", effect=ToolEffect.SIDE_EFFECT, args={}))
    scheduler.add(ToolCallPlan(call_id="4", tool_name="read", effect=ToolEffect.READONLY, args={}))

    first = scheduler.next_runnable_batch()
    second = scheduler.next_runnable_batch()
    third = scheduler.next_runnable_batch()

    assert [call.call_id for call in first] == ["1", "2"]
    assert [call.call_id for call in second] == ["3"]
    assert [call.call_id for call in third] == ["4"]
