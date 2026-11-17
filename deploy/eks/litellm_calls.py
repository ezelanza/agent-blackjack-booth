"""The agent's recent calls through LiteLLM, as the LiteLLM UI's Logs page shows them.

Run by ``deploy/eks/demo.sh calls``, which sets LITELLM_KEY (the master key) and keeps a
tunnel to LiteLLM on localhost:4000.
"""

import json
import os
import urllib.request
from datetime import datetime, timezone

BASE = os.getenv("LITELLM_URL", "http://localhost:4000")
ALIAS = os.getenv("AGENT_KEY_ALIAS", "blackjack-booth-agent")
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # localhost, never the proxy


def get(path: str):
    req = urllib.request.Request(BASE + path, headers={"Authorization": "Bearer " + os.environ["LITELLM_KEY"]})
    return json.loads(opener.open(req, timeout=30).read())


for k in get(f"/key/list?return_full_object=true&key_alias={ALIAS}").get("keys", []):
    print(f"Agent key: {k.get('key_alias')} · models {', '.join(k.get('models') or ['all'])}")

today = datetime.now(timezone.utc).date()
rows = get(f"/spend/logs/ui?page=1&page_size=100&start_date={today}%2000:00:00&end_date={today}%2023:59:59")["data"]
mine = sorted((r for r in rows if (r.get("metadata") or {}).get("user_api_key_alias") == ALIAS),
              key=lambda r: r["startTime"])
print(f"The agent's calls today (UTC): {len(mine)} of the last {len(rows)} on the gateway, newest last\n")
print(f"  {'time':<9} {'routed to':<18} {'seconds':>7}  {'tokens in/out':>13}  status")
for r in mine[-15:]:
    took = (datetime.fromisoformat(r["endTime"]) - datetime.fromisoformat(r["startTime"])).total_seconds()
    status = (r.get("metadata") or {}).get("status") or r.get("status") or ""
    print(f"  {r['startTime'][11:19]:<9} {(r.get('model') or '?').split('/')[-1]:<18} {took:>7.1f}  "
          f"{r.get('prompt_tokens')!s:>6} / {r.get('completion_tokens')!s:<5}  {status}")
