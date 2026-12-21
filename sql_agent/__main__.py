"""Ask a question from the terminal:  python -m sql_agent "How many products do we sell?" """
import argparse
import time

from dotenv import load_dotenv

from .agent import _cell, build_agent
from .llm import get_llm
from .schema import SchemaIndex


def main() -> None:
    parser = argparse.ArgumentParser(prog="sql_agent", description="Ask the Adventure Works database a question.")
    parser.add_argument("question")
    parser.add_argument("--model", help="Ollama model or Azure deployment (default: from .env)")
    args = parser.parse_args()

    load_dotenv()
    agent = build_agent(get_llm(args.model), SchemaIndex.from_database())
    start = time.perf_counter()
    state = agent.invoke({"question": args.question})

    print(f"\n{state['answer']}\n")
    if state["status"] == "answered":
        print(f"SQL: {state['sql']}\n")
        print(" | ".join(state["result"].columns))
        for row in state["result"].rows[:10]:
            print(" | ".join(_cell(v) for v in row))
        print(f"({len(state['result'].rows)} rows)")
    print(f"\n[{state['status']}, {state['attempts']} attempt(s), {time.perf_counter() - start:.1f}s, "
          f"{state.get('input_tokens', 0)} in / {state.get('output_tokens', 0)} out tokens]")


if __name__ == "__main__":
    main()
