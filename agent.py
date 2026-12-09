"""
Groq function-calling agent - Full working version
Uses Groq (llama-3.3-70b-versatile) instead of Gemini.
No quota / 503 problem.
"""

import json
import os
import time

from dotenv import load_dotenv
from groq import Groq

from tools import (
    calculator,
    search_documents,
    index_uploaded_documents,
    list_indexed_documents,
    inspect_uploaded_file,
    analyze_uploaded_dataset,
    generate_python,
    generate_sql,
    generate_dashboard,
    create_er_diagram,
)

from memory import (
    get_memory_context,
    save_memory,
    clear_memory,
)

# ============================================================
# CONFIGURATION - GROQ
# ============================================================

load_dotenv()

API_KEY = os.getenv("GROQ_API_KEY")

if not API_KEY:
    raise ValueError("GROQ_API_KEY is not set in .env")

groq_client = Groq(api_key=API_KEY)

MODEL_NAME = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")

MAX_TOOL_STEPS = 2
MAX_TOOL_TEXT = 4000
MEMORY_LIMIT = 2

LAST_ERROR = ""

# ============================================================
# TOOL DECLARATIONS - GROQ FORMAT
# ============================================================

def _string(description):
    return {"type": "string", "description": description}

TOOL_SPECS = [
    {"type": "function", "function": {"name": "calculator", "description": "Calculate a mathematical expression. Use for arithmetic.", "parameters": {"type": "object", "properties": {"expression": _string("Mathematical expression, e.g. 12*4")}, "required": ["expression"]}}},
    {"type": "function", "function": {"name": "search_documents", "description": "Search uploaded PDF, TXT, MD, DOCX using semantic RAG.", "parameters": {"type": "object", "properties": {"question": _string("Question to search inside documents.")}, "required": ["question"]}}},
    {"type": "function", "function": {"name": "list_indexed_documents", "description": "List all documents currently indexed.", "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {"name": "inspect_uploaded_file", "description": "Inspect CSV, Excel, SQL, Python, PDF, TXT, MD, DOCX file.", "parameters": {"type": "object", "properties": {"filepath": _string("Path or filename")}, "required": ["filepath"]}}},
    {"type": "function", "function": {"name": "analyze_uploaded_dataset", "description": "Analyze CSV or Excel dataset: rows, columns, missing, stats, correlations.", "parameters": {"type": "object", "properties": {"filepath": _string("CSV or Excel path")}, "required": ["filepath"]}}},
    {"type": "function", "function": {"name": "generate_python", "description": "Generate Python code. Do not execute.", "parameters": {"type": "object", "properties": {"requirement": _string("Description of Python code needed")}, "required": ["requirement"]}}},
    {"type": "function", "function": {"name": "generate_sql", "description": "Generate SQL. Do not execute.", "parameters": {"type": "object", "properties": {"requirement": _string("Description of SQL needed")}, "required": ["requirement"]}}},
    {"type": "function", "function": {"name": "generate_dashboard", "description": "Build full dashboard from CSV/Excel: KPIs, charts, insights. Call ONLY for NEW dashboard. If dashboard already built, answer from summary, do not call again.", "parameters": {"type": "object", "properties": {"filepath": _string("CSV or Excel path")}, "required": ["filepath"]}}},
    {"type": "function", "function": {"name": "create_er_diagram", "description": "Create Mermaid ER diagram from SQL schema file.", "parameters": {"type": "object", "properties": {"filepath": _string("SQL file path")}, "required": ["filepath"]}}},
    {"type": "function", "function": {"name": "index_uploaded_documents", "description": "Index PDF, TXT, MD, DOCX into RAG vector DB.", "parameters": {"type": "object", "properties": {"filepath": _string("Document path")}, "required": ["filepath"]}}},
]

AGENT_TOOL = TOOL_SPECS

# ============================================================
# GROQ CALL WITH RETRY
# ============================================================

def generate_with_retry(messages, max_retries=3):
    global LAST_ERROR
    for attempt in range(max_retries):
        try:
            return groq_client.chat.completions.create(
                model=MODEL_NAME,
                messages=messages,
                tools=AGENT_TOOL,
                tool_choice="auto",
                temperature=0.2,
                max_tokens=2000
            )
        except Exception as error:
            message = str(error)
            if any(code in message for code in ["500", "502", "503", "504", "429"]):
                if attempt < max_retries - 1:
                    wait_time = 2 ** attempt
                    print(f"\nGroq busy. Retrying in {wait_time}s...")
                    time.sleep(wait_time)
                    continue
                LAST_ERROR = message
                return None
            raise
    return None

# ============================================================
# HELPERS
# ============================================================

def build_file_context(uploaded_files):
    if not uploaded_files:
        return "No files are currently uploaded."
    lines = ["CURRENT UPLOADED FILES:"]
    for filepath in uploaded_files:
        lines.append(f"- {filepath}")
    lines.append("\nUse the appropriate tool when information from these files is needed. Pass the full path exactly as listed above.")
    return "\n".join(lines)

def _resolve_path(filepath, uploaded_files):
    if not filepath:
        for candidate in uploaded_files or []:
            if candidate.lower().endswith((".csv", ".xlsx", ".xls")):
                return candidate
        return filepath
    if os.path.exists(filepath):
        return filepath
    wanted = os.path.basename(filepath).lower()
    for candidate in uploaded_files or []:
        if os.path.basename(candidate).lower() == wanted:
            return candidate
    return filepath

def _to_tool_text(result):
    if result is None:
        return "No result."
    if isinstance(result, str):
        return result[:MAX_TOOL_TEXT]
    try:
        text = json.dumps(result, indent=2, default=str, ensure_ascii=False)
    except Exception:
        text = str(result)
    return text[:MAX_TOOL_TEXT]

def _chart_title(figure):
    try:
        return figure.layout.title.text or "chart"
    except Exception:
        return "chart"

def describe_dashboard(result, filename):
    lines = [f"Dashboard built from {filename} and displayed to the user."]
    dataframe = result.get("dataframe")
    if dataframe is not None:
        lines.append(f"Rows: {len(dataframe)}, Columns: {len(dataframe.columns)}")
    kpis = result.get("kpis") or []
    if kpis:
        lines.append("\nKPI cards shown:")
        for item in kpis:
            try:
                title, value, note = item
                lines.append(f"- {title}: {value} ({note})")
            except Exception:
                lines.append(f"- {item}")
    figures = result.get("figures") or []
    if figures:
        lines.append("\nCharts shown:")
        for figure in figures:
            lines.append(f"- {_chart_title(figure)}")
    insights = result.get("insights") or []
    if insights:
        lines.append("\nInsights computed:")
        for insight in insights:
            lines.append(f"- {insight}")
    lines.append("\nThe charts are already visible to the user. Describe and interpret them in words. Do not claim to be unable to see them.")
    return "\n".join(lines)

# ============================================================
# TOOL EXECUTION
# ============================================================

def _run_tool(tool_name, args, question, uploaded_files, artifacts):
    if tool_name == "calculator":
        return calculator(args.get("expression", ""))
    if tool_name == "search_documents":
        return search_documents(args.get("question", question), uploaded_files)
    if tool_name == "list_indexed_documents":
        return list_indexed_documents()
    if tool_name == "index_uploaded_documents":
        path = _resolve_path(args.get("filepath", ""), uploaded_files)
        return index_uploaded_documents([path])
    if tool_name == "inspect_uploaded_file":
        path = _resolve_path(args.get("filepath", ""), uploaded_files)
        return inspect_uploaded_file(path)
    if tool_name == "analyze_uploaded_dataset":
        path = _resolve_path(args.get("filepath", ""), uploaded_files)
        return _to_tool_text(analyze_uploaded_dataset(path))
    if tool_name == "generate_dashboard":
        path = _resolve_path(args.get("filepath", ""), uploaded_files)
        result = generate_dashboard(filepath=path)
        if isinstance(result, str):
            return result
        filename = os.path.basename(path)
        summary = describe_dashboard(result, filename)
        artifacts.append({"type": "dashboard", "dashboard": result, "filename": filename, "summary": summary})
        return summary
    if tool_name == "generate_python":
        return generate_python(args.get("requirement", question))
    if tool_name == "generate_sql":
        return generate_sql(args.get("requirement", question))
    if tool_name == "create_er_diagram":
        path = _resolve_path(args.get("filepath", ""), uploaded_files)
        result = create_er_diagram(path)
        if isinstance(result, str):
            return result
        mermaid = result.get("mermaid", "")
        artifacts.append({"type": "mermaid", "mermaid": mermaid, "title": f"ER diagram of {result.get('filename')}"})
        return f"ER diagram created and displayed to the user.\n\nMermaid source:\n{mermaid}"
    return f"Unknown tool: {tool_name}"

# ============================================================
# SYSTEM PROMPT
# ============================================================

def _build_prompt(question, file_context, memory_context):
    return f"""
You are an intelligent personal AI assistant.
You are a GENERAL assistant, NOT a resume-only assistant.
You can answer general questions using your own knowledge.
You also have tools for uploaded files and documents.

TOOL RULES:
- If no files are uploaded, answer general questions normally.
- PDF, TXT, MD and DOCX are searched through RAG.
- CSV and Excel use dataset analysis or dashboard tool, never RAG.
- SQL files use file inspection or ER diagram tool.
- Use calculator for arithmetic.
- Never execute generated Python or SQL.
- Never invent information from uploaded documents. If answer not present, say so clearly.

DASHBOARD RULES:
- Build dashboard only when user asks for NEW one.
- If dashboard summary already appears, charts are already on screen. Answer from summary. Do NOT call dashboard tool again.
- Quote real KPI values and chart names.
- Write what user asked for. Report reads like report, not confirmation.

ANSWER FORMAT:
- Match format user asked for.
- For technical questions: explain simply, give syntax, give one example, explain example.

CURRENT FILES:
{file_context}

CONVERSATION MEMORY:
{memory_context}

CURRENT USER QUESTION:
{question}
"""

# ============================================================
# ASK AGENT - GROQ VERSION
# ============================================================

def ask_agent(question, uploaded_files=None, artifacts=None):
    uploaded_files = uploaded_files or []
    if artifacts is None:
        artifacts = []

    prompt = _build_prompt(
        question=question,
        file_context=build_file_context(uploaded_files),
        memory_context=get_memory_context(limit=MEMORY_LIMIT),
    )

    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": question}]

    for _ in range(MAX_TOOL_STEPS):
        response = generate_with_retry(messages)

        if response is None:
            return _unavailable_message()

        msg = response.choices[0].message
        tool_calls = msg.tool_calls or []

        # No tool -> final answer
        if not tool_calls:
            answer = msg.content or "I could not generate a final answer."
            save_memory(question, answer)
            return answer

        # Run tools
        messages.append({"role": "assistant", "content": msg.content or "", "tool_calls": [{"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}} for tc in tool_calls]})

        for call in tool_calls:
            tool_name = call.function.name
            try:
                args = json.loads(call.function.arguments or "{}")
            except Exception:
                args = {}
            print(f"\nTool selected: {tool_name}")
            try:
                result = _run_tool(tool_name, args, question, uploaded_files, artifacts)
            except Exception as error:
                result = f"Tool '{tool_name}' failed: {error}"
            messages.append({"role": "tool", "tool_call_id": call.id, "content": _to_tool_text(result)})

    for artifact in artifacts:
        if artifact.get("type") == "dashboard":
            answer = f"I built the dashboard for **{artifact.get('filename')}**. The KPI cards, charts and insights are shown below."
            save_memory(question, answer)
            return answer

    answer = "I used several tools but could not finish the answer. Please try asking a narrower question."
    save_memory(question, answer)
    return answer

def _unavailable_message():
    base = "Groq is unavailable or the API quota has been exceeded."
    if not LAST_ERROR:
        return base
    return f"{base}\n\n```\n{LAST_ERROR[:800]}\n```"

agent = ask_agent

# ============================================================
# COMMAND LINE TEST
# ============================================================

if __name__ == "__main__":
    print("\n" + "=" * 60)
    print("GENERAL AI AGENT - GROQ")
    print("=" * 60)
    print("\nType 'exit' to quit, 'clear memory' to wipe history.\n")
    while True:
        try:
            user_question = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break
        if not user_question:
            continue
        if user_question.lower() in ["exit", "quit", "stop", "goodbye"]:
            print("\nGoodbye!")
            break
        if user_question.lower() == "clear memory":
            clear_memory()
            continue
        try:
            print("\nAI:\n")
            print(ask_agent(user_question))
        except Exception as error:
            print(f"\nError: {error}")