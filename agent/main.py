import os
from pathlib import Path
import sys

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

agent_dir = Path(__file__).resolve().parent
project_dir = agent_dir.parent
for candidate in (str(project_dir), str(agent_dir)):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

maafw_dir = project_dir / "maafw"
if maafw_dir.is_dir():
    os.environ["MAAFW_BINARY_PATH"] = str(maafw_dir)

from maa.agent.agent_server import AgentServer
from maa.tasker import Tasker

import agent.action.bazaar_bridge_fishing
import agent.action.claim_tasks
import agent.action.close_game
import agent.action.coastal_fishing
import agent.action.cooking
import agent.action.daily_config
import agent.action.daily_tasks
import agent.action.exploration
import agent.action.fishing
import agent.action.game_key
import agent.action.start_game
import agent.recognition.ui_template


from contextlib import nullcontext
from file_io import data_root


def main():
    agent_log_dir = data_root(project_dir) / "debug" / "agent"
    agent_log_dir.mkdir(parents=True, exist_ok=True)
    Tasker.set_log_dir(str(agent_log_dir))
    if len(sys.argv) < 2:
        print("Usage: python main.py <socket_id>")
        print("socket_id is provided by AgentIdentifier.")
        sys.exit(1)
    socket_id = sys.argv[-1]
    if sys.platform == "darwin":
        from platform_macos import agent_server_abc_guard

        ime_guard = agent_server_abc_guard(on_signal=AgentServer.shut_down)
    else:
        ime_guard = nullcontext()

    with ime_guard:
        AgentServer.start_up(socket_id)
        try:
            AgentServer.join()
        finally:
            AgentServer.shut_down()


if __name__ == "__main__":
    main()
