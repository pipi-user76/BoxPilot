"""部署后核对本地和服务器的前端资源；只执行 GET，不修改服务器。"""

import hashlib
import json
import sys
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parents[1] / "frontend" / "dist"
local = json.loads((root / "version.json").read_text(encoding="utf8"))
base = sys.argv[1].rstrip("/")
if not base.endswith("/ui"):
    base += "/ui"


def fetch(path):
    request = urllib.request.Request(
        base + "/" + path, headers={"Cache-Control": "no-cache"}
    )
    return urllib.request.urlopen(request, timeout=20).read()


remote = json.loads(fetch("version.json"))
assert local["version"] == remote["version"], (
    "前端版本不一致：请完整部署本次提交并重启服务"
)
for name, digest in local["assets"].items():
    data = (
        fetch(name + "?v=" + digest[:16])
        .decode("utf8")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )
    assert hashlib.sha256(data.encode("utf8")).hexdigest() == digest, (
        "资源内容不一致：" + name
    )
print("前端版本和全部静态资源一致：" + local["version"])
