"""Run the local preflight check without requiring a registered MCP client."""
import json
from sim_core.__main__ import preflight

if __name__ == '__main__':
    result=preflight()
    print(json.dumps(result,ensure_ascii=False,indent=2))
    raise SystemExit(0 if result['ok'] else 1)
