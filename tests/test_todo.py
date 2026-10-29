from __future__ import annotations

from bmahs.agent.todo import TaskBoard
from bmahs.agent.tools import ToolRuntime
from bmahs.control import SessionPool
from bmahs.device import DeviceCatalog


def test_replace_and_open_steps() -> None:
    board = TaskBoard()
    out = board.apply(
        {
            "action": "replace",
            "goal": "钢琴曲打到音箱",
            "steps": [
                {"id": "play", "title": "点播"},
                {"id": "route", "title": "路由"},
            ],
        }
    )
    assert out["ok"] is True
    assert board.has_open_steps()
    assert board.next_step() is not None
    assert board.next_step().id == "play"
    board.apply({"action": "update", "steps": [{"id": "play", "status": "done"}]})
    assert board.next_step().id == "route"
    board.apply({"action": "update", "steps": [{"id": "route", "status": "done"}]})
    assert not board.has_open_steps()
    assert "任务完成" in board.prompt_block()


def test_clip_runaway_title() -> None:
    board = TaskBoard()
    loop = "若 A 则 B。" * 40
    out = board.apply(
        {
            "action": "replace",
            "goal": "切到耳机",
            "steps": [{"id": "s1", "title": "占用设备并确认。" + loop}],
        }
    )
    assert out["ok"] is True
    title = board.steps[0].title
    assert len(title) <= 40
    assert "若 A 则 B" not in title


def test_salvage_truncated_todo_json() -> None:
    from bmahs.agent.todo import salvage_todo_args

    raw = (
        '{"action":"replace","goal":"拆除所有路由并释放所有设备",'
        '"steps":[{"id": "1", "title": "列出网关上全部活跃路由与各设备占用状态，确认当前状态。'
        + ("若无需操作则直接结束。若需操作则继续。" * 80)
    )
    salvaged = salvage_todo_args(raw)
    assert salvaged is not None
    assert salvaged["action"] == "replace"
    board = TaskBoard()
    out = board.apply(salvaged)
    assert out["ok"] is True
    assert board.steps[0].title
    assert "若无需" not in board.steps[0].title
    assert out.get("note")


def test_continue_prompt_names_next() -> None:
    board = TaskBoard()
    board.apply(
        {
            "action": "replace",
            "goal": "g",
            "steps": [{"id": "a", "title": "搜歌", "status": "done"}, {"id": "b", "title": "播放"}],
        }
    )
    text = board.continue_prompt()
    assert "播放" in text
    assert "禁止只做文字总结" in text


def test_tool_runtime_todo() -> None:
    board = TaskBoard()
    runtime = ToolRuntime(DeviceCatalog(), SessionPool(agent_id="t"), agent_id="t", todo=board)

    async def _run() -> None:
        result = await runtime.execute(
            "bmahs_todo",
            {"action": "replace", "goal": "听歌", "steps": [{"id": "1", "title": "播放"}]},
        )
        assert result["ok"] is True
        assert board.has_open_steps()

    import asyncio

    asyncio.run(_run())
