"""Google is reached only through the MCP servers it runs, with least access."""
import re
from pathlib import Path

import yaml

root = Path(__file__).resolve().parents[1]


def read(relative_path):
    return (root / relative_path).read_text(encoding="utf-8")


compose = read("modules/docker-compose.yml")
config = yaml.safe_load(read("modules/hermes/config.yaml"))
servers = config["mcp_servers"]

for name in ("GOOGLE_MCP_CLIENT_ID", "GOOGLE_MCP_CLIENT_SECRET"):
    assert f"{name}=${{{name}:-}}" in compose
    for workflow in ("deploy.yml", "deploy-codex-router.yml"):
        assert f"{name}: ${{{{ secrets.{name} }}}}" in read(".github/workflows/" + workflow)
    assert f'"{name}",' in read("modules/hermes/50-seed-defaults")
assert "XDG_CONFIG_HOME=/opt/data/.config" in compose
assert "GTASKS_" not in compose and "8299" not in compose

SCOPE = "https://www.googleapis.com/auth/"
expected = {
    "gmail": ("gmail", {"gmail.readonly"}),
    "google-calendar": ("calendar", {"calendar.events", "calendar.calendarlist.readonly"}),
    "google-tasks": ("tasks", {"tasks"}),
}
for name, (host, scopes) in expected.items():
    server = servers[name]
    assert server["url"] == f"https://{host}mcp.googleapis.com/mcp/v1", name
    assert server["auth"] == "oauth", name
    assert set(server["oauth"]["scope"].split()) == {SCOPE + scope for scope in scopes}, name
    assert server["oauth"]["client_id"] == "${GOOGLE_MCP_CLIENT_ID}", name
    assert server["oauth"]["client_secret"] == "${GOOGLE_MCP_CLIENT_SECRET}", name

# Reading is all that mail allows; no calendar tool changes an existing event.
assert not [t for t in servers["gmail"]["tools"]["include"] if not t.startswith(("get_", "list_", "search_"))]
writes = {t for t in servers["google-calendar"]["tools"]["include"]
          if not t.startswith(("get_", "list_", "search_", "suggest_"))}
assert writes == {"create_event"}

off = set(config["tools"]["connectors"]["disabled_connectors"])
assert {"gmail", "googlecalendar", "googletasks"} <= off

# A skill or prompt may only name a tool that Hermes is allowed to offer.
allowed = {f"mcp__{name.replace('-', '_')}__{tool}" for name in expected for tool in servers[name]["tools"]["include"]}
texts = [read("modules/hermes/50-seed-defaults")]
texts += [p.read_text(encoding="utf-8") for p in (root / "modules/hermes/skills").rglob("*.md")]
named = {tool for text in texts for tool in re.findall(r"mcp__(?:gmail|google_calendar|google_tasks)__[a-z_]+", text)}
assert named and named <= allowed, named - allowed
# The old commands are gone from the image and from what the agent reads.
old = re.compile(r"`(?:gtasks|gcal|gmail|google) (?:tasks|tasklists|events|add|delete|list|read|login|status|logout)\b")
assert not [m for text in texts for m in old.findall(text)]
assert not re.search(r"gtasks|gcal|google_login", read("modules/hermes/Dockerfile"))
# Hermes loads these tools without showing their parameters, so an agent guesses the names of
# Google's older REST API unless it is given the right ones. The jobs without the Tasks skill
# carry them in the prompt.
rest = re.compile(r"\b(?:tasklist|showCompleted|showHidden|showDeleted|dueMin|dueMax)\b")
assert not [m for text in texts for m in rest.findall(text)]
prompts = re.findall(r'^PROMPT = """(.*?)^"""', texts[0], re.S | re.M)
for start in ("The data block above lists what changed", "The data block above has the next 90 days"):
    prompt, = [p for p in prompts if p.startswith(start)]
    assert 'list_tasks` and `filter: {"taskListId": "<id>", "state": "UNCOMPLETED"}`' in prompt and "tool_describe" in prompt, start
print("Google MCP wiring passed")
