#!/bin/bash
cd "$(dirname "$0")" || exit 1
if [ -x "backend/.venv/bin/python" ]; then PY="backend/.venv/bin/python"; else PY="python3"; fi
"$PY" 1688_mcp/install.py
echo
read -n 1 -s -r -p "按任意键退出..."
echo
