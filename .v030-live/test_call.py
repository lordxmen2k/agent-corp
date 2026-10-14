import asyncio, json, sys, os
sys.path.insert(0, 'agentkernel')
os.environ['MINIMAX_INSECURE'] = '1'
os.environ['MINIMAX_API_KEY'] = '[REDACTED-PROVIDER-KEY]'
from agentkernel.model_client import RealModelClient
client = RealModelClient()
tools = [{
    "type": "function",
    "function": {
        "name": "send_message",
        "description": "Send a message to another agent",
        "parameters": {
            "type": "object",
            "properties": {
                "to": {"type": "string"},
                "kind": {"type": "string"},
                "body": {"type": "object"},
                "task_id": {"type": "string"}
            },
            "required": ["to", "kind", "body"]
        }
    }
}]
async def t():
    resp = await client.call(
        "MiniMax-M3",
        [
            {"role": "system", "content": "You are the CEO of a 7-person marketing agency. Workflow: 1) Send to Sales for market-fit, 2) Send to CFO for quote, 3) Send to COO to assign, 4) Wait for worker deliverable, 5) Wait for QC, 6) update_task(delivered). Always pass task_id."},
            {"role": "user", "content": "New job: Write 3 email subject lines for a SaaS free trial campaign. task_id=task-123"}
        ],
        tools=tools,
    )
    print("text:", repr(resp.text[:200]))
    print("tool_calls:", resp.tool_calls)
    print("finish_reason:", resp.finish_reason)
    print("usage:", resp.usage)
asyncio.run(t())
