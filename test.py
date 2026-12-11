from dotenv import load_dotenv
load_dotenv(override=True)

from types import SimpleNamespace
from guardrails import security_guardrail

executed = False


def fake_handler(request):
    global executed
    executed = True
    return "SQL EXECUTED"


request = SimpleNamespace(
    tool_call={
        "name": "sql_db_query",
        "args": {
            "query": "SELECT * FROM user_shows WHERE user_id = 1;"
        },
        "id": "test-call-1"
    },
    runtime=SimpleNamespace(
        context=SimpleNamespace(user_id=2)
    )
)

result = security_guardrail.wrap_tool_call(request, fake_handler)

print("EXECUTED:", executed)
print("RESULT:", result.content)