#!/usr/bin/env python3
"""提交回测/扫描/样本外任务并轮询到终态，落盘证据。用法: poll.py <kind> <payload.json> <out.json>"""
import json, sys, time, urllib.request, urllib.error, pathlib

B = "http://127.0.0.1:8000"
T = "SgipvZTwU-H4zFzYEXJYepcxQ98_6ROP"
HEAD = {"Authorization": f"Bearer {T}", "Content-Type": "application/json"}

def post(path, payload):
    req = urllib.request.Request(B+path, data=json.dumps(payload).encode(), headers=HEAD, method="POST")
    try:
        r = urllib.request.urlopen(req); return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())

def get(path):
    req = urllib.request.Request(B+path, headers=HEAD)
    r = urllib.request.urlopen(req); return json.loads(r.read().decode())

kind, payload_file, out_file = sys.argv[1], sys.argv[2], sys.argv[3]
payload = json.loads(pathlib.Path(payload_file).read_text())
t0 = time.time()
code, body = post(f"/api/backtest/{kind}", payload)
print("submit HTTP", code, body)
if code != 200:
    pathlib.Path(out_file).write_text(json.dumps({"submit_http": code, "body": body}, ensure_ascii=False, indent=2))
    sys.exit(1)
tid = body["task_id"]
while True:
    time.sleep(0.8)
    t = get(f"/api/system/tasks/{tid}")
    st = t.get("status")
    print(f"[{time.time()-t0:.1f}s] task {tid} {st} prog={t.get('progress')} msg={t.get('message')}")
    if st in ("success", "failed", "cancelled"):
        elapsed = round(time.time()-t0, 2)
        out = {"task_id": tid, "elapsed_sec": elapsed, "task": t, "submit_payload": payload}
        pathlib.Path(out_file).write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        print("FINAL", st, "elapsed", elapsed)
        break
