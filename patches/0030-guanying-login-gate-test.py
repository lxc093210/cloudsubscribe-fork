"""补丁 0030 单测：观影已登录回话认作成功 + 验证失败不计无收益熔断。

运行：python3 patches/0030-guanying-login-gate-test.py
"""
import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = ROOT / "push-1.7.19.4/plugins.v3/cloudsubscribe"

passed = failed = 0
def check(name, cond):
    global passed, failed
    if cond:
        passed += 1; print(f"  ok {name}")
    else:
        failed += 1; print(f"  FAIL {name}")

# ---------- 门控：验证失败不熔断，真无收益仍熔断 ----------
spec = importlib.util.spec_from_file_location("demand", BASE / "utils/demand.py")
demand = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demand)

def paid():
    return {"title": "Movie 2160p WEB-DL", "need_unlock": True,
            "unlock_points": 5}

print("== 门控验证失败 ==")
gate = demand.UnlockGate()
for _ in range(3):
    cand = paid()
    cand["_unlock_verification_failed"] = True
    allowed, _ = gate.check(cand)
    gate.record(cand, gained=False)
    check("验证失败后仍放行", allowed)
    check("标记被结算取走", "_unlock_verification_failed" not in cand)
check("验证失败不计无收益", gate.consecutive_no_gain == 0)
check("验证失败不算付费解锁", gate.paid_unlocks == 0)
check("三次验证失败后付费候选仍放行", gate.check(paid())[0] is True)

gate = demand.UnlockGate()
cand = paid(); cand["_unlock_verification_failed"] = True
gate.record(cand, gained=False)
gate.record(paid(), gained=False)   # 真无收益 1
cand = paid(); cand["_unlock_verification_failed"] = True
gate.record(cand, gained=False)     # 验证失败不打断也不叠加
check("真无收益计数保留", gate.consecutive_no_gain == 1)
gate.record(paid(), gained=False)   # 真无收益 2 -> 熔断
allowed, reason = gate.check(paid())
check("真无收益两次仍熔断", allowed is False and "无收益" in reason)

gate = demand.UnlockGate()
gate.record(paid(), gained=False)
gate.record(paid(), gained=True)
check("有收益清零不变", gate.consecutive_no_gain == 0)

# ---------- 观影：已登录回话 -> 成功；真失败照旧抛错 ----------
app = types.ModuleType("app")
log_mod = types.ModuleType("app.log")
log_mod.logger = types.SimpleNamespace(
    info=lambda *a, **k: None, warning=lambda *a, **k: None,
    debug=lambda *a, **k: None, error=lambda *a, **k: None)
sys.modules["app"] = app
sys.modules["app.log"] = log_mod
sys.modules["bs4"] = types.ModuleType("bs4")
sys.modules["bs4"].BeautifulSoup = object
for name in ("pkg", "pkg.search", "pkg.search.guanying", "pkg.utils"):
    mod = types.ModuleType(name); mod.__path__ = []
    sys.modules[name] = mod
parser_mod = types.ModuleType("pkg.search.guanying.parser")
parser_mod.parse_search_results = lambda html: []
sys.modules["pkg.search.guanying.parser"] = parser_mod
http_mod = types.ModuleType("pkg.utils.http_client")
class _Gate:
    @classmethod
    def shared(cls, *a, **k):
        return cls()
http_mod.RequestGate = _Gate
http_mod.gated_idempotent_request = lambda *a, **k: None
http_mod.gated_request = lambda *a, **k: None
http_mod.normalize_proxies = lambda p: None
http_mod.request_error_summary = lambda e: str(e)
http_mod.requests = types.SimpleNamespace(
    Session=lambda **k: types.SimpleNamespace(
        headers={}, cookies=types.SimpleNamespace(
            set=lambda *a: None, get_dict=lambda: {})),
    exceptions=types.SimpleNamespace(
        HTTPError=type("HTTPError", (Exception,), {})))
sys.modules["pkg.utils.http_client"] = http_mod

spec = importlib.util.spec_from_file_location(
    "pkg.search.guanying.client", BASE / "search/guanying/client.py")
client_mod = importlib.util.module_from_spec(spec)
sys.modules["pkg.search.guanying.client"] = client_mod
spec.loader.exec_module(client_mod)
GuanyingClient, GuanyingError = client_mod.GuanyingClient, client_mod.GuanyingError

class FakeResp:
    def __init__(self, payload):
        self._payload = payload
        self.text = ""
        self.url = ""
    def json(self):
        return self._payload

def make_client(payload):
    c = GuanyingClient.__new__(GuanyingClient)
    c.username = "u"; c.password = "p"
    c.base_url = "https://example.invalid"
    c._logged_in = False
    c._ensure_pow = lambda: None
    c._save_session = lambda: None
    c._raw_request = lambda *a, **k: FakeResp(payload)
    return c

print("== 观影登录 ==")
c = make_client({"code": 0, "msg": "当前已处于登录状态，请刷新页面"})
c._login(force=True)
check("已登录回话认作成功", c._logged_in is True)

c = make_client({"code": 200, "msg": "ok"})
c._login(force=True)
check("正常登录成功不变", c._logged_in is True)

for payload, label in [
    ({"code": 0, "msg": "用户名或密码错误"}, "密码错误照旧抛错"),
    ({"code": 0, "msg": "请输入验证码"}, "验证码照旧抛错"),
]:
    c = make_client(payload)
    try:
        c._login(force=True)
        check(label, False)
    except GuanyingError:
        check(label, c._logged_in is False)

print(f"\n0030 test: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
