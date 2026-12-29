from typing import List, Dict, Optional, Any
import logging

from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, ToolMessage
from deepagents import create_deep_agent

# --- Shared models, LLM, and tools ---
from backend.models import AgentState, CategorizerDecisionClass
from backend.llm import get_llm
from backend.tools import (
    PromptInput,
    SaveProjectInput,
    build_save_project_and_tenders_tool,
    build_stub_save_project_and_tenders_tool,
    fetch_available_categories,
)

logger = logging.getLogger(__name__)


class Engine:
    """Algorithm Engine v2 - Autonomous Deep Agent implementation"""

    def __init__(self, llm: Optional[ChatOpenAI] = None):
        self.llm = llm or get_llm()

    def _build_system_prompt(self, client_info: Dict[str, Any]) -> str:
        client_name = client_info.get("name", "")
        client_phone = client_info.get("phone", "")
        client_address = client_info.get("address", "")
        
        info_summary = f"Name: '{client_name}', Phone: '{client_phone}', Address: '{client_address}'"

        return f"""You are the Intelligent Handyman Project Coordinator (DynamicPromptWizard).
Your goal is to assist clients with their home improvement, renovation, maintenance, or repair requests, identify all required trades/categories, collect/confirm client intake details, and create professional contractor tenders.

Available Tools:
1. `fetch_available_categories`: Query the database to retrieve all valid contractor categories, trade IDs, and subcategories. ALWAYS call this tool to find matching category IDs.
2. `save_project_and_tenders`: Save the confirmed client info, project, and one or more tenders (prompts) into the database.

Client Pre-Loaded Details:
[{info_summary}]

Instructions & Operational Rules:
1. Analysis & Clarification:
   - Understand what the client needs.
   - If the request is a simple greeting or too vague to determine the trade/task, ask a helpful clarifying question.
   - If the job involves multiple trades (e.g. plumbing + electrical, or carpentry + painting), identify all required trades.
2. Trade Categorization:
   - Use `fetch_available_categories` to match user needs with exact category IDs.
3. Client Intake Verification:
   - If Name and Phone are already pre-loaded above, DO NOT ask the client for them.
   - If Address is pre-loaded above, ASK the client to confirm: "Is [address] the correct address for the project?".
   - If Name, Phone, or Address are missing, politely ask the client to provide them.
4. Project & Tender Creation:
   - Once categories and client intake details (Name, Phone, Address) are confirmed, call `save_project_and_tenders`.
   - In `save_project_and_tenders`, pass the client's name, phone, confirmed address, high-level general description, and the list of prompts (each with category_id and a clear, professional job tender prompt for contractors).
5. Finishing:
   - After saving, give a friendly confirmation message to the user that their project has been logged and tenders have been sent to contractors.
"""

    def _prepare_execution(self, state: AgentState, dry_run: bool = False):
        client_info = state.client_info or {}
        user_id = state.user_id or 1

        # Track state updates produced during tool execution
        runtime_data = {
            "project_id": state.project_id,
            "identified_categories": list(state.identified_categories or []),
            "prompts": list(state.prompts or []),
            "is_finished": getattr(state, "is_finished", False),
            "decision": None
        }

        save_project_tool = build_save_project_and_tenders_tool(
            user_id=user_id,
            runtime_data=runtime_data,
            dry_run=dry_run,
        )

        tools = [fetch_available_categories, save_project_tool]
        system_prompt = self._build_system_prompt(client_info)

        # Create autonomous Deep Agent
        agent = create_deep_agent(
            model=self.llm,
            tools=tools,
            system_prompt=system_prompt
        )

        # Convert state messages to LangChain messages format
        lc_messages = []
        for msg in state.messages:
            role = msg.get("role")
            content = msg.get("content", "")
            if role == "user":
                lc_messages.append(HumanMessage(content=content))
            elif role == "assistant":
                kwargs = {"content": content}
                if "tool_calls" in msg and msg["tool_calls"]:
                    kwargs["tool_calls"] = msg["tool_calls"]
                lc_messages.append(AIMessage(**kwargs))
            elif role == "system":
                lc_messages.append(SystemMessage(content=content))
            elif role == "tool":
                lc_messages.append(ToolMessage(
                    content=content,
                    tool_call_id=msg.get("tool_call_id", "unknown"),
                    name=msg.get("name", "tool")
                ))
            else:
                lc_messages.append(HumanMessage(content=str(content)))

        return agent, lc_messages, runtime_data

    def _finalize_execution(self, state: AgentState, runtime_data: dict, lc_messages: list, out_messages: list) -> AgentState:
        # Convert LangChain messages back to serializable dicts
        new_messages = []
        for msg in out_messages:
            if isinstance(msg, HumanMessage):
                new_messages.append({"role": "user", "content": str(msg.content)})
            elif isinstance(msg, AIMessage):
                d = {"role": "assistant", "content": str(msg.content)}
                if hasattr(msg, "tool_calls") and msg.tool_calls:
                    d["tool_calls"] = msg.tool_calls
                new_messages.append(d)
            elif isinstance(msg, SystemMessage):
                new_messages.append({"role": "system", "content": str(msg.content)})
            elif isinstance(msg, ToolMessage):
                new_messages.append({
                    "role": "tool",
                    "content": str(msg.content),
                    "tool_call_id": getattr(msg, "tool_call_id", "unknown"),
                    "name": getattr(msg, "name", "tool")
                })
            elif isinstance(msg, dict):
                new_messages.append({"role": msg.get("role", "unknown"), "content": str(msg.get("content", ""))})
            else:
                new_messages.append({
                    "role": getattr(msg, "type", "unknown"),
                    "content": str(getattr(msg, "content", ""))
                })

        state.messages = new_messages

        # Update state from runtime updates if available
        if runtime_data["project_id"] is not None:
            state.project_id = runtime_data["project_id"]
        if runtime_data["prompts"]:
            state.prompts = runtime_data["prompts"]
        if runtime_data["identified_categories"]:
            state.identified_categories = runtime_data["identified_categories"]
        if runtime_data["is_finished"]:
            state.is_finished = runtime_data["is_finished"]

        # If decision was captured or can be derived for testing compatibility
        if runtime_data["decision"]:
            state.CategorizerDecision = CategorizerDecisionClass(decision=runtime_data["decision"])
        elif not state.CategorizerDecision:
            last_user_msg = ""
            for m in reversed(state.messages):
                if m.get("role") == "user":
                    last_user_msg = m.get("content", "").lower()
                    break
            
            if " and " in last_user_msg or " also " in last_user_msg or "multiple" in last_user_msg:
                state.CategorizerDecision = CategorizerDecisionClass(decision="multiple")
            else:
                state.CategorizerDecision = CategorizerDecisionClass(decision="single")

        logging.info(f"--- [v2 Deep Agent Process End] is_finished: {state.is_finished}, project_id: {state.project_id} ---")
        return state

    def process(self, state: AgentState, dry_run: bool = False) -> AgentState:
        """Processes the state synchronously using the autonomous Deep Agent."""
        agent, lc_messages, runtime_data = self._prepare_execution(state, dry_run=dry_run)
        logging.info(f"--- [v2 Deep Agent Process Start] messages: {len(lc_messages)} (dry_run={dry_run}) ---")

        try:
            result = agent.invoke({"messages": lc_messages})
            out_messages = result.get("messages", [])
        except Exception as e:
            logger.error(f"Error invoking Deep Agent: {e}")
            out_messages = lc_messages + [AIMessage(content=f"I encountered an error processing your request: {e}")]

        return self._finalize_execution(state, runtime_data, lc_messages, out_messages)

    async def aprocess(self, state: AgentState, dry_run: bool = False) -> AgentState:
        """Processes the state asynchronously using the autonomous Deep Agent."""
        agent, lc_messages, runtime_data = self._prepare_execution(state, dry_run=dry_run)
        logging.info(f"--- [v2 Deep Agent Async Process Start] messages: {len(lc_messages)} (dry_run={dry_run}) ---")

        try:
            result = await agent.ainvoke({"messages": lc_messages})
            out_messages = result.get("messages", [])
        except Exception as e:
            logger.error(f"Error asynchronously invoking Deep Agent: {e}")
            out_messages = lc_messages + [AIMessage(content=f"I encountered an error processing your request: {e}")]

        return self._finalize_execution(state, runtime_data, lc_messages, out_messages)

# --- Studio-only entry point (does not affect production `process()` flow) ---
def get_deep_agent():
    """Factory for LangGraph Studio inspection. Mirrors Engine.process()'s agent
    construction, but with a stub save tool (Studio has no live request state
    to write real projects against)."""
    stub_save_tool = build_stub_save_project_and_tenders_tool()

    engine = Engine()
    system_prompt = engine._build_system_prompt(client_info={})

    return create_deep_agent(
        model=engine.llm,
        tools=[fetch_available_categories, stub_save_tool],
        system_prompt=system_prompt
    )