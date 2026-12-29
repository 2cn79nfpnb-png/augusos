#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Breathe AI 规划器测试：本地 mock OpenAI 兼容服务器（不发真实网络请求）。"""
import http.server, json, os, shutil, socketserver, subprocess, tempfile, threading
HERE = os.path.dirname(os.path.abspath(__file__))
AIROOT = os.path.normpath(os.path.join(HERE, "..", "..", "profile", "airootfs"))
CLI = os.path.join(AIROOT, "usr/local/bin/augus-breathe")
DEFAULTS = os.path.join(AIROOT, "etc/augusos/breathe")
TMP = tempfile.mkdtemp(prefix="breathe-ai-test-")
HOME = os.path.join(TMP, "home"); CFG = os.path.join(TMP, "cfg"); STATE = os.path.join(TMP, "state"); MODE = os.path.join(TMP, "mode"); FAKEBIN = os.path.join(TMP, "bin")
for d in (HOME, CFG, STATE, MODE, FAKEBIN): os.makedirs(d, exist_ok=True)
MODE_FILE = os.path.join(MODE, "current"); open(MODE_FILE, "w").write("work\n")
open(os.path.join(FAKEBIN, "sysctl"), "w").write("#!/bin/sh\nexit 0\n"); os.chmod(os.path.join(FAKEBIN, "sysctl"), 0o755)
REQS = []; MODE_RESP = {"kind": "ok"}


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        REQS.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": json.loads(raw)})
        if MODE_RESP["kind"] == "err":
            self.send_response(500); self.end_headers(); self.wfile.write(b"mock error"); return
        if MODE_RESP["kind"] == "badjson":
            content = "这不是 JSON"
        else:
            content = json.dumps({
                "title": "🧬 AI 外观提案", "summary": "AI 建议切换深色并调整性能",
                "diagnosis": ["AI 诊断：当前主题可能不符合偏好"], "expected_effect": "界面变深色",
                "actions": [
                    {"type": "theme.set", "mode": "dark", "risk": "low", "reason": "AI 建议深色"},
                    {"type": "sysctl.set", "values": {"vm.swappiness": "20"}, "risk": "low", "reason": "AI 调优"}],
                "verify": [{"type": "theme_mode", "mode": "dark"},
                           {"type": "file_contains", "path": "/etc/sysctl.d/99-augus-breathe.conf", "text": "vm.swappiness = 20"}]},
                ensure_ascii=False)
        body = json.dumps({"choices": [{"message": {"role": "assistant", "content": content}}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)


srv = socketserver.TCPServer(("127.0.0.1", 0), H); port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d/v1" % port
json.dump({"enabled": True, "provider": "augus", "base_url": base, "model": "mock-model"}, open(os.path.join(TMP, "ai.json"), "w"))
json.dump({"model": "augus/mock-model", "provider": {"augus": {"options": {"baseURL": base, "apiKey": "test-secret-key"}}}}, open(os.path.join(TMP, "opencode.json"), "w"))
ENV = os.environ.copy()
for k in list(ENV):
    if k.startswith("AUGUS_") or k in ("DISPLAY", "DBUS_SESSION_BUS_ADDRESS"): ENV.pop(k, None)
ENV.update({"HOME": HOME, "PATH": FAKEBIN + ":/usr/local/bin:/usr/bin:/bin", "AUGUS_BREATHE_CONFIG": CFG, "AUGUS_BREATHE_STATE": STATE,
            "AUGUS_BREATHE_DEFAULTS": DEFAULTS, "AUGUS_MODE_STATE": MODE, "AUGUS_BREATHE_SYSCTL_DIR": os.path.join(TMP, "sysctl.d"),
            "AUGUS_BREATHE_ALLOW_ROOTS": TMP, "AUGUS_AI_STATE": os.path.join(TMP, "ai.json"),
            "AUGUS_OPENCODE_CONFIG": os.path.join(TMP, "opencode.json"), "AUGUS_BREATHE_TEST_ALLOW_NONROOT": "1"})


def run(*args):
    return subprocess.run([CLI] + list(args), env=ENV, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


try:
    r = run("request", "把界面弄好看点", "--planner", "ai", "--json"); assert r.returncode == 0, (r.stdout, r.stderr)
    p = json.loads(r.stdout)["proposal"]
    assert p["source"] == "ai+openai" and [a["type"] for a in p["actions"]] == ["theme.set", "sysctl.set"]
    assert len(REQS) == 1 and REQS[0]["path"] == "/v1/chat/completions" and REQS[0]["auth"] == "Bearer test-secret-key"
    assert REQS[0]["body"]["model"] == "mock-model" and "用户画像" in REQS[0]["body"]["messages"][1]["content"]
    assert [v["type"] for v in p["verify"]] == ["theme_mode", "file_contains"]
    assert p["verify"][1]["path"] == os.path.join(TMP, "sysctl.d", "99-augus-breathe.conf")
    print("PASS: AI 规划器真实 HTTP 调用、鉴权、模型与 profile 注入、verify 归一化")

    open(MODE_FILE, "w").write("root\n")
    r = run("apply", p["id"], "--json"); assert r.returncode == 0, (r.stdout, r.stderr)
    assert json.loads(r.stdout)["status"] == "applied"
    assert os.path.exists(os.path.join(TMP, "sysctl.d", "99-augus-breathe.conf"))
    open(MODE_FILE, "w").write("work\n")
    print("PASS: AI 生成的提案经校验后可在 Root 模式执行并验证（含 theme-engine 阶段名兼容）")

    MODE_RESP["kind"] = "err"
    r = run("request", "优化性能", "--planner", "auto", "--json"); assert r.returncode == 0
    p2 = json.loads(r.stdout)["proposal"]
    assert p2["source"] == "heuristic" and any(a["type"] == "sysctl.set" for a in p2["actions"])
    assert any("AI 规划器不可用" in d for d in p2["diagnosis"])
    print("PASS: AI 500 错误时 auto 回退 heuristic 并说明原因")

    r = run("request", "优化性能", "--planner", "ai", "--json"); assert r.returncode == 1
    assert "AI 规划失败" in (json.loads(r.stdout).get("error", "") if r.stdout.strip().startswith("{") else r.stdout + r.stderr)
    print("PASS: 显式 --planner ai 失败时如实报错")

    MODE_RESP["kind"] = "badjson"
    r = run("request", "清理磁盘", "--planner", "auto", "--json"); assert r.returncode == 0
    p3 = json.loads(r.stdout)["proposal"]
    assert p3["source"] == "heuristic" and any(a["type"] == "package.set" for a in p3["actions"])
    print("PASS: AI 返回非 JSON 时 auto 回退 heuristic")
    print("\nALL BREATHE AI PLANNER TESTS PASSED")
finally:
    srv.shutdown(); shutil.rmtree(TMP, ignore_errors=True)
