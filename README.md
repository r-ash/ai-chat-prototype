# HIV estimates chat prototype

A chat where a Foundry agent answers questions about HIV estimates using only the hivtools
MCP server, and draws charts: `POST /chat` (FastAPI) plus the web UI in `web/`.

```mermaid
sequenceDiagram
    participant UI as Browser (React + assistant-ui)
    participant BE as This app (FastAPI)
    participant F as Foundry Agent Service
    participant MCP as hivtools-mcp
    UI->>BE: POST /chat (message, conversation_id)
    BE->>F: responses.create(agent_reference, conversation, stream)
    F->>MCP: search_hiv_metadata / get_hiv_data (MCP, run by Foundry)
    F-->>BE: stream: text, mcp_call items, function_call show_chart
    BE->>MCP: GET /data (the chart's query)
    BE-->>UI: SSE: text, tool, chart (Vega-Lite + rows)
    BE->>F: function_call_output (summary of what was drawn)
    F-->>BE: stream: the agent's commentary
    BE-->>UI: SSE: text, done
```

- **The agent** lives in Foundry Agent Service. Its definition (model, instructions, the MCP tool
  restricted to two read-only tools, and the `show_chart` function tool) is in
  [app/chat/create_agent.py](app/chat/create_agent.py) and [agent/instructions.md](agent/instructions.md).
- **Charts:** the model calls `show_chart` with a *query and a chart shape, never numbers*. This
  app validates it, fetches the rows itself, refuses charts that would overplot or add up
  overlapping rows, and compiles a Vega-Lite spec captioned with the source label
  ([app/chat/charts.py](app/chat/charts.py)). The model gets back a short summary of what was drawn.
- **The stream** to the browser is our own small SSE protocol ([app/chat/events.py](app/chat/events.py)),
  read by an assistant-ui `LocalRuntime` adapter ([web/src/chatAdapter.ts](web/src/chatAdapter.ts)).
- **Demo mode** (`CHAT_AGENT=demo`, the default) needs no AI: a scripted agent plays one turn
  through the real chart code, so the UI works before the Foundry agent exists.

## Run it

```bash
# 1. The hivtools API, for chart data (in the hivtools-mcp repo), or point HIVTOOLS_API_URL at the deployed one
uv run uvicorn app.main:app --port 8001

# 2. This app
cp .env.example .env              # then fill in
uv run dev                       # http://127.0.0.1:8000, API on /chat

# 3. The UI, with hot reload (proxies /chat to :8000)
cd web && npm install && npm run dev     # http://localhost:5173
# or build it once and let FastAPI serve it on :8000:  npm run build
```

To use the real agent: create it (below), set `CHAT_AGENT=foundry` and
`FOUNDRY_PROJECT_ENDPOINT` in `.env`, run `az login`, and restart.

## Create the Foundry agent

```bash
uv run create-agent --print   # see the definition, no Azure calls
uv run create-agent           # create a new version (needs az login + FOUNDRY_* settings)
```

Run it as above (or `uv run python -m app.chat.create_agent`), not as `uv run create_agent.py`:
the file is part of the `app` package.

The function tool (`show_chart`) is the part that is awkward to set up in the portal, which is
why the definition lives in code. Re-run after editing the instructions; each run is a new
agent version, and `/chat` uses the latest unless `FOUNDRY_AGENT_VERSION` is set.

## Tests

```bash
uv run pytest             # offline, no keys or Azure needed
```

## Foundry setup notes

- **Claude in Foundry needs a paid pay-as-you-go subscription** (free trial, student, credits-only
  and CSP subscriptions are not supported) and Azure Marketplace access to subscribe to the model.
  A GPT deployment works with no code changes.
- Deploy the model in the project (**Models + endpoints > Deploy model**) and put the deployment
  name in `FOUNDRY_AGENT_MODEL`.
- You (and later the app's managed identity) need the **Azure AI User** role on the project to
  call the agent.
