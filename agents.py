import asyncio
import json
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.types import interrupt

from config import get_llm
from mcp_client import current_weather, forecast, list_airlines, list_airports, tavily_search
from state import TravelState

llm = get_llm()

def _llm_text(system: str, prompt: str) -> str:
    response = llm.invoke(
        [
            SystemMessage(content=system),
            HumanMessage(content=prompt),
        ]
    )
    return response.content

def _json_from_llm(text: str) -> dict:
    print("\n========== RAW LLM RESPONSE ==========")
    print(text)
    print("======================================\n")

    start = text.index("{")
    end = text.rindex("}") + 1

    json_text = text[start:end]

    print("\n========== EXTRACTED JSON ==========")
    print(json_text)
    print("====================================\n")

    return json.loads(json_text)


# ══════════════════════════════════════════════════════════════════════════
#  MCP RESULT FORMATTERS
#  MCP tool calls come back as content blocks like:
#      [{'type': 'text', 'text': '<json-or-plain-string>', 'id': '...'}]
#  Storing that raw structure in state (and later dumping it into an LLM
#  prompt) produces the ugly "[{'type': 'text' ..." output. These helpers
#  unwrap it into plain data, then format it into clean markdown.
# ══════════════════════════════════════════════════════════════════════════
def _extract_mcp_payload(raw: Any) -> Any:
    try:
        if isinstance(raw, list) and raw and isinstance(raw[0], dict) and "text" in raw[0]:
            text = raw[0]["text"]
        elif isinstance(raw, dict) and "text" in raw:
            text = raw["text"]
        else:
            text = raw

        if isinstance(text, str):
            try:
                return json.loads(text)
            except Exception:
                return text
        return text
    except Exception:
        return raw


def _format_hotel_results(raw: Any) -> str:
    payload = _extract_mcp_payload(raw)
    if not isinstance(payload, dict) or "results" not in payload:
        # Fall back to a short, non-ugly summary rather than a raw dump
        text = str(payload) if not isinstance(payload, dict) else ""
        return (text[:400] + "…") if len(text) > 400 else (text or "No hotel data available.")

    lines = []
    for item in payload.get("results", [])[:5]:
        title = (item.get("title") or "Untitled").strip()
        url = item.get("url", "")
        content = (item.get("content") or "").strip()
        snippet = content[:220].rsplit(" ", 1)[0] + "…" if len(content) > 220 else content
        line = f"**{title}**"
        if snippet:
            line += f"  \n{snippet}"
        if url:
            line += f"  \n[Source]({url})"
        lines.append(line)

    return "\n\n".join(lines) if lines else "No hotel results found."


def _format_current_weather(raw: Any) -> str:
    payload = _extract_mcp_payload(raw)
    if not isinstance(payload, dict) or "temperature_c" not in payload:
        return "Current weather data unavailable."
    return (
        f"**{payload.get('city', '')}** — {payload.get('condition', '')}  \n"
        f"🌡️ {payload.get('temperature_c')}°C (feels like {payload.get('feels_like_c')}°C)  \n"
        f"💧 Humidity: {payload.get('humidity')}%  \n"
        f"💨 Wind: {payload.get('wind_speed')} m/s"
    )


def _format_forecast(raw: Any) -> str:
    payload = _extract_mcp_payload(raw)
    if not isinstance(payload, dict) or "forecast" not in payload:
        return "Forecast data unavailable."
    lines = [
        f"- {entry.get('datetime', '')}: {entry.get('temperature')}°C, {entry.get('weather', '')}"
        for entry in payload.get("forecast", [])[:5]
    ]
    return "\n".join(lines) if lines else "No forecast data available."


# with guardrail
def supervisor_agent(state: TravelState):
    query = state["user_query"]
            
    # INPUT GUARDRAIL
    guardrail_prompt = f"""
    Determine whether the following request is a valid travel planning request.

    Return only JSON in this format:

    {{
        "allowed": true,
        "reason": ""
    }}

    User request:
    {query}
    """

    guardrail_raw = _llm_text(
        "You are an input validation guardrail. Return strict JSON only.",
        guardrail_prompt,
    )

    guardrail_result = _json_from_llm(guardrail_raw)

    if not guardrail_result.get("allowed", False):
        reason = guardrail_result.get(
            "reason",
            "Request rejected by input guardrail."
        )

        return {
            "selected_agents": [],
            "trip_constraints": {},
            "supervisor_reasoning": reason,
            "final_response": reason,
            "messages": [
                AIMessage(content=f"Guardrail blocked request: {reason}")
            ],
            "llm_calls": state.get("llm_calls", 0) + 1,
        }


    # supervisor logic is starting from here:

    prompt = f"""
You are the supervisor of a real-world multi-agent travel planning system.

Decide which specialist agents are needed for this user request.

Available agents:
- flight_agent: use when flights, airports, airlines, routes, or airfare guidance are needed
- hotel_agent: use when hotels, stays, neighborhoods, or accommodation are needed
- weather_agent: use when weather, climate, season, packing, or forecast is useful
- budget_agent: use when budget, affordability, cost, or price constraints are mentioned
- itinerary_agent: almost always needed to produce the travel plan

Return only JSON with this schema:
{{
  "selected_agents": ["flight_agent", "hotel_agent", "weather_agent", "budget_agent", "itinerary_agent"],
  "trip_constraints": {{
    "destination": "",
    "origin": "",
    "duration": "",
    "budget": "",
    "travel_style": "",
    "special_preferences": []
  }},
  "reasoning": ""
}}

User request:
{query}
"""

    raw = _llm_text(
        "You route work to specialist agents. Return strict JSON only.",
        prompt,
    )

    parsed = _json_from_llm(raw)
    selected = parsed["selected_agents"]

    return {
        "selected_agents": selected,
        "trip_constraints": parsed["trip_constraints"],
        "supervisor_reasoning": parsed["reasoning"],
        "messages": [AIMessage(content="Supervisor created the agent plan.")],
        "llm_calls": state.get("llm_calls", 0) + 1,
    }


def flight_agent(state: TravelState):
    query = state["user_query"]
    constraints = state["trip_constraints"]
    destination = constraints["destination"]

    airports = asyncio.run(list_airports(destination, limit=10))
    airlines = asyncio.run(list_airlines("", limit=10))

    prompt = f"""
Create flight guidance for this trip.

User request:
{query}

Trip constraints:
{constraints}

Airport MCP data:
{str(airports)[:3000]}

Airline MCP data:
{str(airlines)[:3000]}

Include likely departure/arrival airports, relevant airlines,
estimated duration, fare range, peak season warning,
and booking advice.
"""

    result = _llm_text(
        "You are a flight planning specialist.",
        prompt,
    )

    return {
        "flight_results": result,
        "messages": [AIMessage(content="Flight agent completed.")],
        "llm_calls": state.get("llm_calls", 0) + 1,
    }


def hotel_agent(state: TravelState):
    query = f"Best hotels and areas to stay for: {state['user_query']}"
    raw_result = asyncio.run(tavily_search(query))
    formatted = _format_hotel_results(raw_result)

    return {
        "hotel_results": formatted,
        "messages": [AIMessage(content="Hotel agent completed.")],
        "llm_calls": state.get("llm_calls", 0) + 1,
    }


def weather_agent(state: TravelState):
    constraints = state["trip_constraints"]
    city = constraints["destination"]

    weather_data = asyncio.run(current_weather(city))
    forecast_data = asyncio.run(forecast(city))

    current_text = _format_current_weather(weather_data)
    forecast_text = _format_forecast(forecast_data)

    result = f"**Current Conditions**\n\n{current_text}\n\n**Next Few Hours**\n\n{forecast_text}"

    return {
        "weather_results": result,
        "messages": [AIMessage(content="Weather agent completed.")],
        "llm_calls": state.get("llm_calls", 0) + 1,
    }


def budget_agent(state: TravelState):
    prompt = f"""
Analyze whether this trip plan is realistic for the user's budget.

User request:
{state['user_query']}

Constraints:
{state.get('trip_constraints', {})}

Flight results:
{state.get('flight_results', '')}

Hotel results:
{state.get('hotel_results', '')}

Weather results:
{state.get('weather_results', '')}

Return a concise budget assessment with:
1. estimated cost categories
2. risk areas
3. money-saving suggestions
4. whether the plan seems feasible
"""

    result = _llm_text(
        "You are a practical travel budget analyst.",
        prompt,
    )

    return {
        "budget_results": result,
        "messages": [AIMessage(content="Budget agent completed.")],
        "llm_calls": state.get("llm_calls", 0) + 1,
    }


def itinerary_agent(state: TravelState):
    prompt = f"""
Create a clear draft travel itinerary.

User request:
{state['user_query']}

Trip constraints:
{state.get('trip_constraints', {})}

Flight results:
{state.get('flight_results', '')}

Hotel results:
{state.get('hotel_results', '')}

Weather results:
{state.get('weather_results', '')}

Budget results:
{state.get('budget_results', '')}

Make the output structured, practical, and ready for human review.
"""

    result = _llm_text(
        "You are an expert itinerary planner.",
        prompt,
    )

    approval_request = f"""
Please review this draft travel plan.

{result}

Reply with approval or feedback.
"""

    return {
        "itinerary": result,
        "approval_request": approval_request,
        "messages": [AIMessage(content="Draft itinerary created for human review.")],
        "llm_calls": state.get("llm_calls", 0) + 1,
    }


def human_approval_agent(state: TravelState):
    feedback = interrupt(
        {
            "question": "Do you approve this itinerary?",
            "draft_itinerary": state.get("itinerary", ""),
            "approval_request": state.get("approval_request", ""),
            "expected_response": {
                "approved": True,
                "feedback": "Optional feedback for revision",
            },
        }
    )

    approved = feedback["approved"]
    human_feedback = feedback["feedback"]

    return {
        "approved": approved,
        "human_feedback": human_feedback,
        "messages": [AIMessage(content="Human approval step completed.")],
    }


def final_response_agent(state: TravelState):
    if state["approved"]:
        prompt = f"""
The human approved this draft itinerary.

Produce the final polished travel plan.

Draft itinerary:
{state['itinerary']}

Budget notes:
{state['budget_results']}
"""
    else:
        prompt = f"""
The human did not approve the draft.

Original user request:
{state['user_query']}

Draft itinerary:
{state['itinerary']}

Human feedback:
{state['human_feedback']}

Budget notes:
{state['budget_results']}
"""

    result = _llm_text(
        "You produce final user-ready travel plans.",
        prompt,
    )

    return {
        "final_response": result,
        "messages": [AIMessage(content=result)],
        "llm_calls": state.get("llm_calls", 0) + 1,
    }