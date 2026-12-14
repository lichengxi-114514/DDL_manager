"""启动入口：python server.py [--port 8000]"""
from __future__ import annotations

import argparse

from timeplanner.api import create_server


def main() -> None:
    parser = argparse.ArgumentParser(description="DDL_manager 分档时间规划平台（本地单用户）")
    parser.add_argument("--port", type=int, default=8000, help="监听端口（默认 8000）")
    args = parser.parse_args()
    server = create_server(args.port)
    print(f"DDL_manager 已启动：http://localhost:{args.port}（Ctrl+C 退出）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
