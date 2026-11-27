from __future__ import annotations

import argparse
import json
import os

from .cloud import Cloud, FirebaseGateway
from .config import DATABASE_URL, Config
from .project import Project


def main() -> int:
    parser = argparse.ArgumentParser(prog="office-climate")
    parser.add_argument("action", choices=["run", "check", "list", "verify", "upload", "download"])
    parser.add_argument("--workspace", default="workspace")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--step", type=int, default=1)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--cloud", action="store_true")
    parser.add_argument("--run-id")
    parser.add_argument("--transfer-id")
    parser.add_argument("--url", default=os.environ.get("FIREBASE_DATABASE_URL", DATABASE_URL))
    parser.add_argument("--credentials", default="")
    args = parser.parse_args()
    try:
        project = Project(args.workspace)
        config = Config(
            days=1 if args.quick else args.days,
            step_minutes=5 if args.quick else args.step,
            repeats=2 if args.quick else 5,
        )
        cloud = (
            Cloud(FirebaseGateway(args.url, args.credentials))
            if args.cloud or args.action in {"upload", "download"}
            else None
        )
        match args.action:
            case "list":
                result = project.database.runs()
            case "run":
                result = project.verify(project.create(config))
            case "check":
                result = project.check(config, cloud)
            case "verify":
                if not args.run_id:
                    raise ValueError("Specify --run-id.")
                result = project.verify(args.run_id)
            case "upload":
                runs = project.database.runs()
                if not args.run_id and not runs:
                    raise ValueError("Create a simulation before uploading.")
                result = project.upload(args.run_id or runs[0]["run_id"], cloud)
            case "download":
                result = project.download(cloud, args.run_id, args.transfer_id)
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        if args.action == "check" and result["firebase"]["status"] == "failed":
            return 1
        return 0
    except Exception as error:
        message = (
            str(error)
            if isinstance(error, (ValueError, FileNotFoundError))
            else f"{type(error).__name__}: the operation could not be completed. Check the connection, credentials and local permissions."
        )
        print(json.dumps({"status": "failed", "error": message}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
