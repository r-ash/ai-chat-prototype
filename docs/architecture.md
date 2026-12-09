# Architecture: Naomi AI assistant

Solid green = built in this prototype. Dashed orange = future / to discuss.

## 1. System overview

```mermaid
flowchart LR
    User(["User<br/>country HIV programme team"])

    subgraph Client["Client: Naomi web app front end"]
        UI["Warnings and findings panel"]
        Render["Renders UI from structured JSON<br/>banner / table / chart"]
    end

    subgraph Backend["Backend: FastAPI"]
        Explain["POST /explain/foundry<br/>POST /explain/claude"]
        FindingsAPI["POST /findings"]
        Cache["Cache of explanations<br/>for fixed messages"]
        Guard["Output guard:<br/>reject unknown finding IDs,<br/>fill in rows and values from code"]
    end

    subgraph Det["Deterministic checks"]
        Checks["Checks, e.g. ART up then down then up,<br/>programme vs Spectrum mismatch"]
        Rank["Severity score + stable finding IDs"]
        Locate["Locate source rows<br/>by district, year, sex, age"]
    end

    subgraph AgentBox["Agent: Pydantic AI"]
        Agent["Agent<br/>system prompt + output schema"]
        Tools["Tools the agent can call"]
    end

    subgraph ToolSet["Tools, possibly behind an MCP server"]
        QueryTool["Query findings / source rows"]
        PlotTool["Plot tool<br/>returns a chart spec or image"]
        LookupTool["Look up Naomi message docs"]
    end

    KB[("Knowledge base<br/>Naomi message catalogue,<br/>docs, past explanations")]
    Data[("Naomi source data<br/>ART, ANC, survey, Spectrum PJNZ")]

    subgraph Models["Model providers"]
        FoundryGPT["Foundry: GPT"]
        FoundryClaude["Foundry: Claude"]
        ClaudeAPI["Claude API direct"]
    end

    subgraph Quality["Evaluation and operations"]
        Evals["Agent evaluations<br/>golden findings, LLM judge, CI"]
        Obs["Observability<br/>logs, tracing, token cost"]
        Gov["Governance<br/>data sharing rules, keys, PII"]
    end

    User --> UI
    UI -->|"message or run request"| Explain
    UI -->|"analyse my inputs"| FindingsAPI
    Explain --> Agent
    Explain -.-> Cache
    FindingsAPI --> Checks
    Data --> Checks
    Checks --> Rank --> Locate
    Rank -->|"summaries only, not raw data"| Agent
    Agent <--> Tools
    Tools --> QueryTool
    Tools --> PlotTool
    Tools --> LookupTool
    QueryTool --> Locate
    LookupTool --> KB
    Agent --> FoundryGPT
    Agent --> FoundryClaude
    Agent --> ClaudeAPI
    Agent -->|"text + JSON display hints"| Guard
    Locate -->|"real rows and values"| Guard
    Guard -->|"validated JSON"| Render
    Render --> UI

    Evals -.-> Agent
    Evals -.-> Checks
    Obs -.-> Backend
    Obs -.-> Agent
    Gov -.-> Models

    classDef built fill:#d4edda,stroke:#2e7d32,color:#000
    classDef future fill:#fff3e0,stroke:#e65100,stroke-dasharray: 5 5,color:#000
    class Explain,Agent,FoundryGPT,FoundryClaude,ClaudeAPI built
    class FindingsAPI,Cache,Guard,Checks,Rank,Locate,Tools,QueryTool,PlotTool,LookupTool,KB,Evals,Obs,Gov,Render,UI,Data future
```

## 2. Findings flow (the idea to prototype next)

The AI never finds rows or invents numbers. Code finds them, the AI explains and prioritises.

```mermaid
sequenceDiagram
    actor U as User
    participant C as Client
    participant B as FastAPI backend
    participant D as Deterministic checks
    participant A as Agent
    participant M as Model
    participant G as Output guard

    U->>C: Open "review inputs"
    C->>B: POST /findings (dataset id)
    B->>D: Run all checks on source data
    D-->>B: Findings: id, check, severity, summary, row refs
    B->>A: Finding summaries + context (no raw rows)
    A->>M: Prompt + output schema
    opt Agent needs more detail
        M-->>A: Tool call (query rows / plot)
        A->>D: Fetch rows or chart data for finding id
        D-->>A: Rows or chart spec
        A->>M: Tool result
    end
    M-->>A: Ranked finding ids, text, display hints
    A-->>B: Structured output
    B->>G: Check ids exist, attach real rows and values
    G-->>B: Validated UI payload
    B-->>C: JSON: rank, headline, explanation, display type, rows
    C-->>U: Banner, table or chart per finding
```

## 3. Things worth discussing

| Area | Question |
|---|---|
| Deterministic checks | Which checks first? How is severity scored? Who owns the check list: Naomi R code or this service? |
| Data access | Does the backend read Naomi's files and database directly, call the R package, or receive uploads? |
| MCP | Do we need an MCP server at all, or are plain Pydantic AI tools enough? MCP pays off if other agents or tools (e.g. Claude Desktop) should reuse the same tools. |
| Plotting | Should the AI return a chart spec (e.g. Vega-Lite) for the front end to draw, or call a plot tool that returns an image? A spec is easier to test and restyle. |
| Knowledge base | Static message catalogue lookup is enough to start. Is retrieval (embeddings) warranted, or just stuff the relevant docs in the prompt? |
| Evaluations | A small set of saved findings with expected IDs and ranking, plus a check that no invented numbers appear. Run on every prompt or model change. |
| Cost and latency | Cache fixed-message explanations. Use a small model (Haiku-class) for explanations and keep a bigger one for ranking only if evals show it helps. |
| Privacy | Which data may go to the direct Claude API vs only to Foundry in your Azure tenant? Send summaries, not raw rows. |
| Failure modes | If the AI call fails, fall back to the deterministic order and plain message text. |
| Auth and users | How does the backend know which user or dataset a request is about, and who may see which district? |
| Languages | Naomi is translated (en, fr, pt). Should explanations follow the user's language? |
| Feedback loop | Thumbs up/down on explanations, stored for evals. |
