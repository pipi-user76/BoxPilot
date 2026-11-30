"""固定静态资源版本；部署前可重跑，不依赖本地 .env 或运行数据。"""

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "frontend" / "dist"


def generate():
    # Git 在 Windows/Linux 的换行转换不应导致同一提交产生不同资源版本。
    assets = {
        str(p.relative_to(ROOT)).replace("\\", "/"): hashlib.sha256(
            p.read_text(encoding="utf8").encode("utf8")
        ).hexdigest()
        for p in ROOT.rglob("*")
        if p.suffix in (".css", ".js")
    }
    pattern = re.compile(r'((?:src|href)=["\'])([^"\'?]+)(?:\?[^"\']*)?(["\'])')
    for p in ROOT.glob("*.html"):

        def replace(m):
            path = m[2]
            return (
                m[1] + path + "?v=" + assets[path][:16] + m[3]
                if path in assets
                else m[0]
            )

        value = pattern.sub(replace, p.read_text(encoding="utf8"))
        p.write_bytes(value.encode("utf8"))
    version = hashlib.sha256(json.dumps(assets, sort_keys=True).encode()).hexdigest()[
        :16
    ]
    manifest = {"version": version, "assets": assets}
    (ROOT / "version.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf8"
    )
    return version


if __name__ == "__main__":
    print(generate())
