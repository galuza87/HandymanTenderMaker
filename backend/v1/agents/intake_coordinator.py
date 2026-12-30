import re
from backend.llm import get_llm
from backend.services.address_hitl import (
    build_address_hitl_request,
    build_document_hitl_request,
)
from backend.services.test_evaluator import is_hitl_draft_message
from backend.tools import (
    build_confirm_and_save_document_tool,
    build_fetch_past_feedback_tool,
    build_update_open_topics_tool,
    reject_document,
)
from backend.v1.agents.base import GraphState
from langchain_core.messages import AIMessage
from langgraph.prebuilt import create_react_agent as create_agent

# Try to import sentence-transformers, fail gracefully if not ready yet
try:
    from sentence_transformers import SentenceTransformer
    embedder = SentenceTransformer('all-MiniLM-L6-v2')
except ImportError:
    embedder = None

def intake_node(state: GraphState) -> dict:
    """Collects and confirms client contact details, then saves the project.

    Uses any client details already present in `state["client_info"]` to
    avoid re-asking for information the system already has, confirms a
    pre-loaded address rather than silently trusting it, and once name,
    phone, and address are settled, saves the client and project via the
    `save_client_and_project` tool.

    Args:
        state: The current graph state. Reads `state["messages"]`,
            `state["client_info"]`, `state["user_id"]`, and
            `state["project_id"]`.

    Returns:
        A dict with updated `messages` and `project_id`. `next_agent` is set
        to "TenderCreator" once the project has been saved, or loops back to
        "IntakeCoordinator" if information is still being collected or
        confirmed.

    Note:
        No evaluator is wired for this node yet. If one is added
        (eval/intake_judge.py), its SYSTEM_PROMPT must be kept in sync
        with any future change to this node's collection/confirmation
        logic.
    """

    llm = get_llm()
    tool_context = {
        "open_topics": list(state.get("open_topics", [])),
        "has_fetched_past_feedback": bool(state.get("has_fetched_past_feedback", False)),
    }
    address_confirmed = bool(state.get("address_confirmed", False))

    # Deterministic Address HITL pause right before showing the final tender draft
    if (
        tool_context["has_fetched_past_feedback"]
        and not tool_context["open_topics"]
        and not address_confirmed
    ):
        hitl_req = build_address_hitl_request(
            client_id=state.get("user_id"),
            client_info=state.get("client_info", {}),
        )
        prompt_text = hitl_req.prompt or (
            f"Before I prepare your final project draft, is **{hitl_req.main_address}** "
            "the correct address for this project?"
        )
        return {
            "messages": list(state.get("messages", [])) + [AIMessage(content=prompt_text)],
            "next_agent": "IntakeCoordinator",
            "project_id": state.get("project_id"),
            "confirmed_job_description": state.get("confirmed_job_description"),
            "open_topics": tool_context["open_topics"],
            "has_fetched_past_feedback": tool_context["has_fetched_past_feedback"],
            "address_confirmed": False,
            "hitl_request": hitl_req.model_dump(),
        }

    feedback_tool = build_fetch_past_feedback_tool(
        context=tool_context,
        identified_categories=state.get("identified_categories"),
        embedder=embedder,
    )
    save_tool = build_confirm_and_save_document_tool(
        user_id=state.get("user_id", 1) or 1,
        dry_run=bool(state.get("dry_run", False)),
    )
    update_topics_tool = build_update_open_topics_tool(context=tool_context)

    client_info_str = f"{state.get('client_info', {})}"
    topics_str = f"{tool_context['open_topics']}" if tool_context["open_topics"] else "None"
    has_fetched_str = "YES" if tool_context["has_fetched_past_feedback"] else "NO"
    system_prompt = (
        "You are the Intake Coordinator.\n"
        f"CRITICAL INSTRUCTION: You have these client details pre-loaded: {client_info_str}\n"
        f"PAST FEEDBACK FETCHED YET: {has_fetched_str}\n"
        f"CURRENT OPEN TOPICS (must be resolved): {topics_str}\n\n"
        "Your PRIMARY GOAL depends on the current state:\n"
        "1. IF 'PAST FEEDBACK FETCHED YET' is NO:\n"
        "   - You MUST immediately call the `fetch_past_feedback` tool with a draft of the job description.\n"
        "   - DO NOT show the draft to the user yet. Just call the tool.\n\n"
        "2. IF 'PAST FEEDBACK FETCHED YET' is YES AND 'CURRENT OPEN TOPICS' is NOT 'None' AND 'CURRENT OPEN TOPICS' is NOT '[]':\n"
        "   - Your ONLY job is to ask the user the questions required to resolve those topics.\n"
        "   - DO NOT output the Markdown draft at all. Just ask the questions.\n"
        "   - As the user answers questions, call `update_open_topics` to remove them.\n\n"
        "3. IF 'PAST FEEDBACK FETCHED YET' is YES AND ('CURRENT OPEN TOPICS' is 'None' OR 'CURRENT OPEN TOPICS' is '[]') (all topics resolved):\n"
        "   - ALL required details and the project address are ALREADY collected and confirmed.\n"
        "   - DO NOT ask any more questions.\n"
        "   - DO NOT ask the user to confirm, verify, or repeat a model number or any detail they already provided (we do not have a model validation tool).\n"
        "   - Immediately output ONLY the structured job description in the EXACT Markdown format below:\n"
        "\n"
        "MARKDOWN FORMAT TO USE (ONLY for step 3):\n"
        "**[Major Category Name]**\n\n"
        "**Description:**\n"
        "[General Description including all details gathered from the user]\n\n"
        "**Address:**\n"
        "[Address]\n\n"
        "---\n\n"
        "ADDITIONAL RULES:\n"
        "- Never ask to confirm a model number or detail the user already gave.\n"
        "- If the user explicitly confirms the markdown document in free text (e.g., 'Yes', 'Looks good'), call `confirm_and_save_document` passing the EXACT markdown document, then output ALL_DONE.\n"
        "- If the user says 'No' or wants to edit via chat, update the draft or call `reject_document`."
    )
    
    agent = create_agent(
        model=llm,
        tools=[feedback_tool, save_tool, reject_document, update_topics_tool],
        prompt=system_prompt,
    )
    
    try:
        result = agent.invoke({"messages": state["messages"]})
        last_message = result["messages"][-1]
        content_str = last_message.content if hasattr(last_message, 'content') else last_message.get("content", "")
        
        project_id = state.get("project_id")
        next_agent = "IntakeCoordinator"
        confirmed_job_description = state.get("confirmed_job_description")
        
        # Check tool outputs from the result messages
        for msg in reversed(result["messages"]):
            if getattr(msg, "type", "") == "tool":
                if "SAVED_PROJECT_" in str(msg.content):
                    match = re.search(r'SAVED_PROJECT_(\d+)_WITH_DOC:\n(.*)', str(msg.content), re.DOTALL)
                    if match:
                        project_id = int(match.group(1))
                        confirmed_job_description = match.group(2).strip()
                        next_agent = "TenderCreator"
                        
                        clean_content = re.sub(r'ALL_DONE', '', content_str).strip()
                        if not clean_content:
                            clean_content = "Perfect! Your document is confirmed. I'm preparing the final tenders for the contractors now."
                        
                        if hasattr(last_message, 'content'):
                            result["messages"][-1] = AIMessage(content=clean_content)
                        else:
                            result["messages"][-1]["content"] = clean_content
                    break
                elif "REJECTED_DOCUMENT" in str(msg.content):
                    # Route back to previous collection node
                    if state.get("CategorizerDecision") and getattr(state.get("CategorizerDecision"), "has_subtasks", False):
                        next_agent = "MultiTaskArchitect"
                    else:
                        next_agent = "ContractorCategorizer"
                        
                    clean_content = "I've routed you back so you can fix the details. What needs to change?"
                    if hasattr(last_message, 'content'):
                        result["messages"][-1] = AIMessage(content=clean_content)
                    else:
                        result["messages"][-1]["content"] = clean_content
                    break
            
        # If feedback was just fetched & all topics resolved, pause for Address HITL before draft
        if (
            next_agent == "IntakeCoordinator"
            and tool_context["has_fetched_past_feedback"]
            and not tool_context["open_topics"]
            and not address_confirmed
        ):
            hitl_req = build_address_hitl_request(
                client_id=state.get("user_id"),
                client_info=state.get("client_info", {}),
            )
            prompt_text = hitl_req.prompt or (
                f"Before I prepare your final project draft, is **{hitl_req.main_address}** "
                "the correct address for this project?"
            )
            result["messages"][-1] = AIMessage(content=prompt_text)
            return {
                "messages": result["messages"],
                "next_agent": "IntakeCoordinator",
                "project_id": project_id,
                "confirmed_job_description": confirmed_job_description,
                "open_topics": tool_context["open_topics"],
                "has_fetched_past_feedback": tool_context["has_fetched_past_feedback"],
                "address_confirmed": False,
                "hitl_request": hitl_req.model_dump(),
            }

        hitl_payload = None
        if (
            next_agent == "IntakeCoordinator"
            and address_confirmed
            and not tool_context["open_topics"]
            and not confirmed_job_description
            and isinstance(content_str, str)
            and is_hitl_draft_message(content_str)
        ):
            hitl_payload = build_document_hitl_request(content_str).model_dump()

        return {
            "messages": result["messages"],
            "next_agent": next_agent,
            "project_id": project_id,
            "confirmed_job_description": confirmed_job_description,
            "open_topics": tool_context["open_topics"],
            "has_fetched_past_feedback": tool_context["has_fetched_past_feedback"],
            "address_confirmed": address_confirmed,
            "hitl_request": hitl_payload,
        }
    except Exception as e:
        return {"messages": state["messages"] + [{"role": "assistant", "content": f"Intake error: {e}"}]}
