#!/usr/bin/env python3
"""
RescueSync API Server

Usage:
    python3 run_api.py           # starts on http://localhost:8000
    python3 run_api.py --port 9000
"""

import argparse
import uvicorn

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    print(f"\n  RescueSync API starting on http://{args.host}:{args.port}")
    print(f"  Docs: http://localhost:{args.port}/docs\n")

    uvicorn.run(
        "rescuesync.api.app:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
    )
