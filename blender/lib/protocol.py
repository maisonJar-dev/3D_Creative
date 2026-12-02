"""How Blender scripts talk to the Python app: one JSON object per stdout line."""

import argparse
import json
import sys


def emit(event: str, **data) -> None:
    print("@@STUDIO " + json.dumps({"event": event, **data}), flush=True)


def parse_args(spec: dict[str, dict]) -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    for name, kwargs in spec.items():
        parser.add_argument(name, **kwargs)
    return parser.parse_args(argv)
