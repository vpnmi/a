# 宝塔 Python 项目常用入口，与 reply_server.py 同一应用
import os
import sys

_ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(_ROOT)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import uvicorn
from reply_server import app

if __name__ == "__main__":
    port = int(os.environ.get("API_PORT", "18080"))
    uvicorn.run(app, host="0.0.0.0", port=port)
