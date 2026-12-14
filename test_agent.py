#!/usr/bin/env python3
"""Offline tests with mocks — no real NoTrack/Telegram keys needed."""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
os.environ.setdefault("NOTRACK_API_KEY", "fake-key")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "fake-token")
os.environ.setdefault("OWNER_ID", "12345")
import agent  # noqa: E402

sent = []
agent.send = lambda chat_id, text, reply_markup=None: sent.append(str(text))


def test_dangerous():
    assert agent.is_dangerous("rm -rf /")
    assert agent.is_dangerous("rm -rf ~")
    assert agent.is_dangerous("mkfs.ext4 /dev/block/sda")
    assert agent.is_dangerous("reboot")
    assert not agent.is_dangerous("ls -la ~")
    assert not agent.is_dangerous("pkg install -y python")
    assert not agent.is_dangerous("rm old_file.txt")
    print("dangerous-detection OK")


def test_file_tools():
    a = agent.Agent()
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "sub", "hello.txt")
        out = a.run_tool(1, "write_file", {"path": p, "content": "سلام GM"})
        assert "نوشته شد" in out
        assert a.run_tool(1, "read_file", {"path": p}) == "سلام GM"
        listing = a.run_tool(1, "list_dir", {"path": d})
        assert "sub" in listing
        assert "پیدا نشد" in a.run_tool(1, "read_file", {"path": p + "x"})
    print("file-tools OK")


def test_run_command():
    a = agent.Agent()
    out = a.run_tool(1, "run_command", {"command": "echo hello-termux"})
    assert "hello-termux" in out and "کد خروج: 0" in out
    print("run-command OK")


def test_tool_loop_mocked():
    """Model first asks for a tool, then gives final answer."""
    a = agent.Agent()
    calls = {"n": 0}

    def fake_model(messages):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"role": "assistant", "content": None, "tool_calls": [{
                "id": "call1", "type": "function",
                "function": {"name": "run_command",
                             "arguments": json.dumps({"command": "echo done-42"})}}]}
        # second call must contain the tool result
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        assert tool_msgs and "done-42" in tool_msgs[-1]["content"]
        return {"role": "assistant", "content": "انجام شد GM ✅"}

    a.call_model = fake_model
    sent.clear()
    a.handle_task(1, "یه دستور اجرا کن")
    assert calls["n"] == 2
    assert any("انجام شد" in s for s in sent)
    assert not a.busy
    print("tool-loop OK")


def test_owner_only():
    sent.clear()
    agent.handle_message({"chat": {"id": 999}, "from": {"id": 999},
                          "text": "سلام"})
    assert sent == []  # stranger ignored
    agent.handle_message({"chat": {"id": 12345}, "from": {"id": 12345},
                          "text": "/status"})
    assert any("مدل" in s for s in sent)
    print("owner-only OK")


def test_env_parse():
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / ".env"
        p.write_text('NOTRACK_API_KEY="abc"\nOWNER_ID=777\n# comment\n')
        env = agent.load_env(p)
        assert env["NOTRACK_API_KEY"] in ("abc", "fake-key")  # env var wins
        assert env["OWNER_ID"] in ("777", "12345")
    print("env-parse OK")


if __name__ == "__main__":
    test_dangerous()
    test_file_tools()
    test_run_command()
    test_tool_loop_mocked()
    test_owner_only()
    test_env_parse()
    print("ALL TESTS PASSED ✅")
