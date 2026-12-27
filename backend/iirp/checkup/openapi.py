"""This feature's own API contract, kept next to its stock page tab.

``python -m iirp.checkup.openapi`` writes frontend/src/features/checkup/openapi.json;
``--check`` only compares. The tab's types are generated from that file.
"""

import argparse
import json

from fastapi import FastAPI

from iirp.checkup.api import router
from iirp.config import ROOT

SCHEMA = ROOT / "frontend/src/features/checkup/openapi.json"


def contract() -> dict:
    app = FastAPI(title="IIRP checkup", version="1")
    app.include_router(router)
    return app.openapi()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        if json.loads(SCHEMA.read_text()) != contract():
            raise SystemExit("checkup OpenAPI drift: run python -m iirp.checkup.openapi, "
                             "then npm run generate:api in frontend")
        print("checkup OpenAPI matches the routes")
        return
    SCHEMA.write_text(json.dumps(contract(), ensure_ascii=False, indent=2) + "\n")
    print(f"{SCHEMA.relative_to(ROOT)} exported")


if __name__ == "__main__":
    main()
