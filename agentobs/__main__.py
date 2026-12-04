"""Agentforce observability demo data: python3 -m agentobs demos/{slug} facts|plan|apply|refresh|redate|verify|reset"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agentobs import seed  # noqa: E402

if __name__ == "__main__":
    seed.main(sys.argv[1:])
