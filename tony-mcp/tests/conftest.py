"""Keep every test away from the real screen and the real trajectories folder."""

import os
import tempfile

os.environ.setdefault("TONY_MCP_TRAJECTORIES", tempfile.mkdtemp(prefix="tony-mcp-test-"))
os.environ.setdefault("TONY_MCP_INPUT", "pyautogui")  # same backend on every machine
