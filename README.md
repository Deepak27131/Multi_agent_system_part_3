# 🪐 PlanMyTrip AI — Real-World Multi-Agent Travel Planner

A supervisor-orchestrated, **multi-agent** travel planning system built with **LangGraph**, featuring an **input guardrail**, a **human-in-the-loop approval step**, persistent conversation memory via **PostgreSQL**, and a chat-style **Streamlit** frontend with authentication.

🔗 **Live demo:** [http://13.63.62.113:8501/](http://13.63.62.113:8501/)

---

## 📸 Screenshots

**Login / Sign up**

![Login page](screenshots/login-page.png)

**Main dashboard — chat-style trip planner**

![Dashboard](screenshots/dashboard.png)

---

## 🧠 How It Works — Agent Architecture

```
                         ┌─────────────┐
                         │  Supervisor  │  ← input guardrail runs first
                         └──────┬───────┘
                                │ decides which agents are needed
           ┌──────────┬─────────┼─────────┬──────────┐
           ▼          ▼         ▼         ▼          ▼
      ✈️ Flight   🏨 Hotel  🌤️ Weather  💰 Budget  🗓️ Itinerary
           │          │         │         │          │
           └──────────┴─────────┴─────────┴──────────┘
                                │
                       🧑‍⚖️ Human Approval  ← interrupt() pauses the graph
                                │
                       (approve / request revision)
                                │
                        🧠 Final Response
```

- **Supervisor Agent** — reads the user's request, runs an **input guardrail** (rejects non-travel requests before any other agent runs), then decides which specialist agents are actually needed and extracts structured trip constraints (`destination`, `origin`, `duration`, `budget`, `travel_style`, `special_preferences`) as JSON.
- **Flight / Hotel / Weather / Budget Agents** — run only if the Supervisor selected them, each pulling live data via MCP tools (see below) and/or an LLM call.
- **Itinerary Agent** — synthesizes everything into a draft plan.
- **Human Approval Agent** — uses LangGraph's `interrupt()` to **pause the graph** and hand the draft back to the user in the UI. The user approves it as-is or sends feedback for a revision — nothing is finalized without a human in the loop.
- **Final Response Agent** — produces the polished, final travel plan (incorporating human feedback if the draft wasn't approved as-is).

### 🛡️ Guardrail
Before any planning happens, the Supervisor sends the request to an **input validation guardrail** (a dedicated LLM check) that returns `{"allowed": true/false, "reason": "..."}`. If the request isn't a genuine travel-planning request, the graph short-circuits immediately with a rejection message — no downstream agents or tool calls are wasted on off-topic or malicious input.

### 🧑‍⚖️ Human-in-the-Loop
The `human_approval_agent` node calls `langgraph.types.interrupt()`, which pauses execution and returns control to the Streamlit app with `"__interrupt__"` in the result. The frontend then shows the draft itinerary with an approval UI (Yes / No + feedback). Submitting resumes the graph with `Command(resume={"approved": ..., "feedback": ...})`, continuing exactly where it left off — powered by the **PostgreSQL checkpointer**, so state survives across requests/reruns.

---

## 🛠️ Tech Stack

| Layer | Technology |
|---|---|
| Orchestration | LangGraph (`StateGraph`, `interrupt`, `Command`, `PostgresSaver`) |
| LLM | ChatGroq (Llama 3.3 70B) via `langchain_groq` |
| Tools (MCP) | Tavily Search (hotels), AviationStack (flights/airports/airlines), OpenWeather (weather/forecast) — all via `langchain_mcp_adapters` |
| Frontend | Streamlit (chat-style UI, `st.chat_input`, `st.chat_message`) |
| Auth & storage | PostgreSQL — hashed-password accounts, admin panel |
| Deployment | AWS EC2 (Ubuntu), systemd (auto-restart), Nginx (reverse proxy) |

---

## ✨ Features

- 🔐 **Login / Sign up / Logout** — accounts stored in Postgres with SHA-256 hashed passwords (never plaintext); a `demo / demo1234` account works out of the box with no setup.
- 💬 **Chat-style UI** — conversation history stays visible above, input box pinned to the bottom (`st.chat_input`), just like chatting with an assistant.
- 🧭 **Live agent pipeline tracker** — visually shows which agents ran for each request.
- 🧑‍⚖️ **Human-in-the-loop approval** — you review and approve/revise every draft itinerary before it's finalized.
- 🛡️ **Input guardrail** — rejects non-travel requests before wasting any agent calls.
- 🛠️ **Admin panel** — whitelisted usernames (`ADMIN_USERNAMES` env var) can view all registered accounts and login activity directly in the sidebar.
- 🖼️ Destination imagery and quick-suggestion prompts for a natural "real travel agency" feel.

---

## 🐛 Problems Found & Fixed

While building and testing this, the following real issues came up and were fixed:

1. **Raw MCP JSON dumped as agent output** — `hotel_agent` and `weather_agent` were storing the raw MCP tool response (`[{'type': 'text', 'text': '{"query":...'}]`) directly into state, which then leaked into the UI *and* into downstream LLM prompts (itinerary/budget agents). Fixed by adding parsers (`_extract_mcp_payload`, `_format_hotel_results`, `_format_current_weather`, `_format_forecast`) that unwrap and reformat the payload into clean markdown.
2. **Hardcoded Windows paths in `mcp_client.py`** — stdio MCP server paths were hardcoded to `E:\Multi_agent_system_part_3\...`, which broke on Linux (EC2). Replaced with a cross-platform `_venv_python()` helper that auto-detects `Scripts/python.exe` (Windows) vs `bin/python` (Linux), with a `sys.executable` fallback.
3. **Postgres schema mismatch on signup** (`column "username" does not exist`) — an earlier `users` table (from an older schema) already existed, so `CREATE TABLE IF NOT EXISTS` silently did nothing. Fixed with a migration step that `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` for every required column, and relaxes old `NOT NULL` constraints.
4. **Logout button became unreachable** — it only lived in the sidebar, which the user can collapse. Moved a Logout button into the main header as well, and set `initial_sidebar_state="expanded"`.
5. **Literal `**bold**` asterisks showing in the UI** — LLM output (markdown) was being injected into custom-styled HTML `<div>` cards via `unsafe_allow_html`, which doesn't parse markdown syntax. Added a lightweight `md()` converter (bold, italics, bullets, headings, line breaks → real HTML) applied everywhere agent text is rendered.
6. **`Special Preferences` chip showing raw Python list repr** (`['3-star to 4-star hotels', ...]`) — fixed by joining list values into a clean comma-separated string before rendering.
7. **`ConnectionResetError: [WinError 10054]` during a run** — a transient network failure on an external API call (Mistral/Tavily/flight API) crashed the whole pipeline. Recommended fix: wrap each agent's external calls with retries and per-node error isolation so one flaky call doesn't kill the entire graph (see *Known limitations* below for current status).

---

## 📁 Project Structure

```
Multi_agent_system_part_3/
├── app.py                  # Streamlit frontend (chat UI, auth, admin panel)
├── agents.py                # All LangGraph node functions (supervisor, flight, hotel, weather, budget, itinerary, human_approval, final_response)
├── graph.py                  # Builds and compiles the StateGraph + Postgres checkpointer
├── state.py                  # TravelState TypedDict schema
├── config.py                  # Env vars + LLM factory (ChatGroq)
├── mcp_client.py               # MultiServerMCPClient setup (Tavily / AviationStack / Weather)
├── weather_mcp_server.py        # Custom MCP server exposing OpenWeather tools
├── aviationstack-mcp/            # Separate MCP server package for flight/airport/airline data
├── requirements.txt
└── .env                        # (not committed) API keys & DATABASE_URL
```

---

## ⚙️ Environment Variables

Create a `.env` file (never commit this) with:

```env
GROQ_MODEL=llama-3.3-70b-versatile
GROQ_API_KEY=your_groq_key
TAVILY_API_KEY=your_tavily_key
AVIATION_STACK_API_KEY=your_aviationstack_key
OPENWEATHER_API_KEY=your_openweather_key
DATABASE_URL=postgresql://user:pass@host:5432/dbname
ADMIN_USERNAMES=demo
```

---

## 🚀 Run Locally

```bash
python -m venv langgraph_env3
source langgraph_env3/bin/activate      # Windows: langgraph_env3\Scripts\activate
pip install -r requirements.txt

cd aviationstack-mcp
python -m venv .venv
source .venv/bin/activate               # Windows: .venv\Scripts\activate
pip install -e .
deactivate
cd ..

streamlit run app.py
```

Demo login: **`demo / demo1234`** — or sign up for your own account (stored in Postgres).

---

## ☁️ Deployment (AWS EC2)

Deployed on an Ubuntu EC2 instance with:
- **systemd** — the app auto-restarts on crash and auto-starts on server reboot
- **Nginx** — reverse proxy in front of Streamlit (port 8501 → port 80)
- (optional) **Certbot** — free HTTPS certificate for a custom domain

Current live instance: `http://13.63.62.113:8501/`

---

## ⚠️ Known Limitations / Next Steps

- External API calls (LLM, Tavily, AviationStack, OpenWeather) don't yet have automatic retry logic — a transient network blip can fail a run. Planned fix: retry-with-backoff + per-agent error isolation so one flaky call doesn't take down the whole pipeline.
- Chat history is per-`thread_id` / session — not yet aggregated into a single "all my trips" view across devices.
- No rate limiting on signup/login yet.

---

## 📄 License

MIT recommended for personal/portfolio projects.
