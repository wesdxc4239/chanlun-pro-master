"""PR1 结构原型本地服务。

用法：
    python3 demo/serve.py                 # 默认端口 8781，服务 out/prototype_pr1
    python3 demo/serve.py --port 8802
    python3 demo/serve.py --dir /abs/path # 服务指定目录

只读本地文件，不连外网；Ctrl+C 结束。
"""
from __future__ import annotations

import argparse
import http.server
import os
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIR = ROOT / "out" / "prototype_pr1"
HTML_NAME = "chanops_prototype_pr1.html"


def pick_port(preferred: int) -> int:
    for port in [preferred] + list(range(preferred + 1, preferred + 20)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("0.0.0.0", port))
                return port
            except OSError:
                continue
    raise SystemExit(f"端口 {preferred} 起 20 个都被占用，请用 --port 指定")


def main() -> None:
    ap = argparse.ArgumentParser(description="PR1 结构原型本地服务")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PROTO_PORT", "8781")))
    ap.add_argument("--dir", default=str(DEFAULT_DIR))
    args = ap.parse_args()

    serve_dir = Path(args.dir).resolve()
    html = serve_dir / HTML_NAME
    if not html.exists():
        raise SystemExit(f"页面不存在：{html}（先运行 python3 demo/build_demo.py）")

    port = pick_port(args.port)
    os.chdir(serve_dir)

    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, fmt, *a):
            pass

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

    srv = http.server.ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print("=" * 70)
    print(f"[prototype] 页面：http://127.0.0.1:{port}/{HTML_NAME}")
    print(f"[prototype] 数据：http://127.0.0.1:{port}/demo_data.json")
    print(f"[prototype] 目录：{serve_dir}")
    print("[prototype] Ctrl+C 结束")
    print("=" * 70, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[prototype] 已停止")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
