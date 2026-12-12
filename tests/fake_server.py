"""Run the web UI with the fake LLM + fake Adzuna (no keys, no cost): python -m tests.fake_server"""
import os
os.environ.setdefault("SCOUT_DB", "data/fake.db")

import pathlib
import uvicorn

from scout import llm, tools
from tests import conftest

fake = conftest.FakeAdzuna(total=140)
llm.structured_call = conftest.fake_structured
llm.tool_model = conftest._no_tool_model
tools._cache_path = lambda params: pathlib.Path("/nonexistent/x.json")
tools.adzuna_get = lambda *a: fake(*a)

from api.server import app  # noqa: E402  (import after patching)

if __name__ == "__main__":
    uvicorn.run(app, port=8765)
