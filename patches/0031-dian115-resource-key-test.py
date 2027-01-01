"""补丁 0031 回归：Dian115 资源 key 服务端获取（mock 客户端，无网络）。"""
import importlib.util
import sys
import types

# stub app.log 与相对导入依赖，只测 resource.py 的 key 解析逻辑
app = types.ModuleType("app")
log = types.ModuleType("app.log")
log.logger = types.SimpleNamespace(debug=lambda *a, **k: None,
                                   info=lambda *a, **k: None,
                                   warning=lambda *a, **k: None,
                                   error=lambda *a, **k: None)
sys.modules["app"] = app
sys.modules["app.log"] = log

BASE = "plugins.v3/cloudsubscribe"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# 构造包层级 stub，满足 resource.py 的相对导入
for pkg in ("pkg", "pkg.search", "pkg.search.dian115", "pkg.utils"):
    m = types.ModuleType(pkg)
    m.__path__ = []
    sys.modules[pkg] = m

client_mod = types.ModuleType("pkg.search.dian115.client")


class Dian115Error(RuntimeError):
    def __init__(self, message, code="", status_code=0):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


client_mod.Dian115Client = object
client_mod.Dian115Error = Dian115Error
sys.modules["pkg.search.dian115.client"] = client_mod

security_mod = types.ModuleType("pkg.search.dian115.security")
security_mod.share_path = lambda sid: f"/s/{sid}"
sys.modules["pkg.search.dian115.security"] = security_mod

cache_mod = types.ModuleType("pkg.utils.cache")
cache_mod.cached_resource_call = lambda cache, key, loader, **kw: loader()
cache_mod.create_platform_ttl_cache = lambda *a, **k: {}
cache_mod.normalize_platform_cache_key = lambda v: v
sys.modules["pkg.utils.cache"] = cache_mod

resource = load("pkg.search.dian115.resource",
                f"{BASE}/search/dian115/resource.py")


class FakeClient:
    _email = "t@example.com"

    def __init__(self, detail_failures=0):
        self.calls = []
        self.detail_failures = detail_failures
        self.key_seq = 0

    def request_json(self, method, path, current, params=None, **kw):
        self.calls.append((path, dict(params or {})))
        if path.endswith("/tmdb/detail"):
            return {"code": "ok", "detail": {"title": "沙丘",
                                             "original_title": "Dune"}}
        if path.endswith("/tmdb/search"):
            return {"code": "ok", "items": [
                {"tmdb_id": 841, "media_type": "movie",
                 "detail_url": "/r/WRONG"},
                {"tmdb_id": 438631, "media_type": "movie",
                 "detail_url": "/r/REALKEY"},
            ]}
        if path.endswith("/resource-detail"):
            if self.detail_failures > 0:
                self.detail_failures -= 1
                raise Dian115Error("资源地址无效", code="bad_request")
            return {"code": "ok", "resource": {"tmdb_id": 438631},
                    "shares": [{"id": 1}]}
        raise AssertionError(path)


# 1) 正常取 key + detail
svc = resource.Dian115ResourceService(FakeClient())
out = svc.resource_detail(438631, "movie", 0)
assert out["resource_key"] == "REALKEY", out
assert out["resource_path"] == "/r/REALKEY"
assert len(out["shares"]) == 1
print("ok1 resolve+detail")

# 2) key 缓存：第二次不再调 tmdb/detail
fake = FakeClient()
svc = resource.Dian115ResourceService(fake)
svc.resource_detail(438631, "movie", 0)
n_detail = sum(1 for p, _ in fake.calls if p.endswith("/tmdb/detail"))
svc.resource_detail(438631, "movie", 0)
n_detail2 = sum(1 for p, _ in fake.calls if p.endswith("/tmdb/detail"))
assert n_detail == n_detail2 == 1, fake.calls
print("ok2 key cache")

# 3) bad_request 失效重取一次后成功
fake = FakeClient(detail_failures=1)
svc = resource.Dian115ResourceService(fake)
out = svc.resource_detail(438631, "movie", 0)
assert out["resource_key"] == "REALKEY"
print("ok3 bad_request refresh")

# 4) 搜不到 -> resource_key_not_found
class EmptyClient(FakeClient):
    def request_json(self, method, path, current, params=None, **kw):
        if path.endswith("/tmdb/detail"):
            return {"code": "ok", "detail": {"title": "不存在"}}
        return {"code": "ok", "items": []}


svc = resource.Dian115ResourceService(EmptyClient())
try:
    svc.resource_detail(999999, "movie", 0)
    raise AssertionError("should raise")
except Dian115Error as e:
    assert e.code == "resource_key_not_found", e.code
print("ok4 not found")

print("ALL PASS")
