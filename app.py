"""五命令入口。参数与评测程序传入的完全一致，内部实现不限。

    python app.py build    --rules RULES --config CONFIG --out BUILD_DIR
    python app.py infer    --input INPUT --artifacts BUILD_DIR --out PREDICTIONS
    python app.py annotate --input INPUT --targets TARGETS --artifacts BUILD_DIR --out ANNOTATIONS
    python app.py iterate  --base BUILD_DIR --feedback FEEDBACK --input REPAIR --out CANDIDATE
    python app.py evaluate --plugin ID --inputs INPUTS --outputs OUTPUTS --references REFS --out REPORT
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit.build import compile_rules  # noqa: E402
from audit.commands import infer as infer_cmd  # noqa: E402
from audit.config import load_env  # noqa: E402


def cmd_build(args) -> int:
    manifest = compile_rules.build(
        Path(args.rules), Path(args.config), Path(args.out), force=args.force
    )
    print(f"built {len(manifest['entries'])} rule artifacts -> {args.out}")
    return 0


def cmd_infer(args) -> int:
    load_env(ROOT / ".env")
    perceiver = None
    if args.perceiver == "vlm":
        from audit.perceive.vlm import from_env

        data_root = Path(args.data_root) if args.data_root else Path(args.input).parent
        perceiver = from_env(data_root, cache_dir=Path(args.cache) if args.cache else None)
        print(f"perceiver = vlm ({perceiver.model})")
    else:
        print("perceiver = null (no vision)")
    stats = infer_cmd.infer(
        Path(args.input), Path(args.artifacts), Path(args.out),
        perceiver=perceiver, data_root=Path(args.data_root) if args.data_root else None,
    )
    print(f"wrote {stats['units']} predictions -> {args.out}")
    return 0


def cmd_annotate(args) -> int:
    raise SystemExit("annotate: not implemented yet (P4)")


def cmd_iterate(args) -> int:
    raise SystemExit("iterate: not implemented yet (P4)")


def cmd_evaluate(args) -> int:
    raise SystemExit("evaluate: not implemented yet (P4)")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="app.py")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("build")
    p.add_argument("--rules", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--force", action="store_true", help="clear a non-empty output dir first")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("infer")
    p.add_argument("--input", required=True)
    p.add_argument("--artifacts", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--perceiver", choices=["null", "vlm"], default="null")
    p.add_argument("--data-root", default=None, help="materials 的相对路径根目录（默认取 input 所在目录）")
    p.add_argument("--cache", default=None, help="感知缓存目录")
    p.set_defaults(func=cmd_infer)

    p = sub.add_parser("annotate")
    p.add_argument("--input", required=True)
    p.add_argument("--targets", required=True)
    p.add_argument("--artifacts", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_annotate)

    p = sub.add_parser("iterate")
    p.add_argument("--base", required=True)
    p.add_argument("--feedback", required=True)
    p.add_argument("--input", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_iterate)

    p = sub.add_parser("evaluate")
    p.add_argument("--plugin", required=True)
    p.add_argument("--inputs", required=True)
    p.add_argument("--outputs", required=True)
    p.add_argument("--references", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_evaluate)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
