"""补丁 0025 单测：观影 get_resources 分 tab 取 pan/bt 并合并。

运行：python3 patches/0025-guanying-tab-test.py
用桩模块隔离 app.log / bs4 / http_client，只测 client.py 的真实代码。
"""
import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLIENT = ROOT / "repo/plugins.v3/cloudsubscribe/search/guanying/client.py"

# --- 桩模块 ---
app = types.ModuleType("app")
log_mod = types.ModuleType("app.log")
log_mod.logger = types.SimpleNamespace(
    info=lambda *a, **k: None, warning=lambda *a, **k: None, debug=lambda *a, **k: None
)
sys.modules["app"] = app
sys.modules["app.log"] = log_mod
sys.modules["bs4"] = types.ModuleType("bs4")
sys.modules["bs4"].BeautifulSoup = object

# 相对导入 .parser 与 ...utils.http_client 需要包结构
for name in ("pkg", "pkg.search", "pkg.search.guanying", "pkg.utils"):
    mod = types.ModuleType(name)
    mod.__path__ = []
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
        headers={}, cookies=types.SimpleNamespace(set=lambda *a: None, get_dict=lambda: {})
    ),
    exceptions=types.SimpleNamespace(HTTPError=type("HTTPError", (Exception,), {})),
)
sys.modules["pkg.utils.http_client"] = http_mod

spec = importlib.util.spec_from_file_location("pkg.search.guanying.client", CLIENT)
client_mod = importlib.util.module_from_spec(spec)
sys.modules["pkg.search.guanying.client"] = client_mod
spec.loader.exec_module(client_mod)
GuanyingClient, GuanyingError = client_mod.GuanyingClient, client_mod.GuanyingError


class FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def make_client(responses):
    c = GuanyingClient.__new__(GuanyingClient)
    calls = []

    def fake_get(path, params=None):
        calls.append((path, params))
        return FakeResp(responses[params["tab"]])

    c._authorized_get = fake_get
    return c, calls


# 1) pan+bt 都成功 -> 合并
c, calls = make_client({
    "pan": {"code": 200, "panlist": {"id": [1]}},
    "bt": {"code": 200, "downlist": {"list": {"m": ["x"]}}},
})
out = c.get_resources("mv", "EW4G")
assert out["panlist"] == {"id": [1]} and out["downlist"] == {"list": {"m": ["x"]}}, out
assert [p["tab"] for _, p in calls] == ["pan", "bt"], calls

# 2) 单 tab 返回裸 0（旧接口行为）-> 用另一 tab，不抛错
c, _ = make_client({"pan": 0, "bt": {"code": 200, "downlist": {"list": {}}}})
out = c.get_resources("tv", "ABC")
assert "downlist" in out and "panlist" not in out, out

# 3) 两 tab 都失败 -> 抛错且带真实 code/msg
c, _ = make_client({"pan": {"code": 403, "msg": "无权限"}, "bt": 0})
try:
    c.get_resources("mv", "EW4G")
    raise AssertionError("should raise")
except GuanyingError as e:
    assert "403" in str(e) and "无权限" in str(e), e

# 4) 参数校验不变
c, _ = make_client({})
try:
    c.get_resources("xx", "EW4G")
    raise AssertionError("should raise")
except GuanyingError:
    pass

print("0025 guanying tab test: ALL PASS")
