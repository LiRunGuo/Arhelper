"""
ARH CLI entry point (reference hermes_cli/main.py's argparse subcommand architecture)

Usage:
    arh                     # default = arh chat (interactive chat)
    arh chat                # interactive chat (same as above)
    arh config              # show current configuration
    arh config edit         # open config.yaml with $EDITOR
    arh config set K=V      # modify a configuration item
    arh doctor              # self-check
    arh backup              # package ~/.arh as tar.gz
    arh migrate-home        # move repo-local data/ to ~/.arh/
    arh skills list         # list loaded skills
    arh version             # show version
    arh --help              # help

Installation:
    pip install -e .
    # After installation, `arh` command will be available in PATH
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path


ARH_VERSION = "0.2.0-alpha"


def _cmd_chat(args) -> int:
    """Default subcommand: start interactive CLI"""
    # Use old main.py startup path
    import asyncio
    import os as _os
    from arh.core.app import ARHApp
    from arh.core.logger import get_logger

    # --resume <id> passed to CLIAdapter via environment variable (read by adapter.init)
    if getattr(args, "resume", None):
        _os.environ["ARH_RESUME_SESSION"] = args.resume

    async def _run():
        app = ARHApp(config_path=args.config or "config.yaml")
        try:
            await app.init()
            await app.start()
        except KeyboardInterrupt:
            get_logger("arh").info("收到中断信号，ing停止...")
            await app.stop()
        except Exception as e:
            get_logger("arh").critical(f"ARH 启动Failed: {e}", exc_info=True)
            await app.stop()
            return 1
        return 0

    return asyncio.run(_run()) or 0


def _cmd_config(args) -> int:
    """arh config [show|edit|set|path]"""
    from arh.core.paths import get_config_path, get_env_path, display_home

    sub = args.action or "show"

    if sub == "path":
        print(f"Config: {get_config_path()}")
        print(f".env:   {get_env_path()}")
        return 0

    if sub == "edit":
        cfg_path = get_config_path()
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        if not cfg_path.exists():
            # Copy repo template
            repo_cfg = Path(__file__).resolve().parent.parent / "config.yaml"
            if repo_cfg.exists():
                cfg_path.write_text(repo_cfg.read_text(encoding="utf-8"), encoding="utf-8")
                print(f"✓ Created from template {cfg_path}")
        editor = os.environ.get("EDITOR") or os.environ.get("VISUAL") or "vim"
        try:
            subprocess.run([editor, str(cfg_path)], check=False)
        except FileNotFoundError:
            print(f"✗ Editor not found {editor!r}，Please set $EDITOR environment variable")
            return 1
        return 0

    if sub == "show":
        from arh.core.config import get_config
        cfg_path = get_config_path()
        if not cfg_path.exists():
            print(f"(Config file does not exist: {cfg_path})")
            print(f"Run `arh config edit` to create")
            return 0
        print(f"# Config path: {cfg_path}")
        print(f"# ARH_HOME:    {display_home()}")
        print()
        print(cfg_path.read_text(encoding="utf-8"))
        return 0

    if sub == "set":
        # arh config set key=value
        if not args.kv or "=" not in args.kv:
            print("Usage: arh config set <key>=<value>  （e.g.: arh config set llm.model=gpt-4）")
            return 1
        import yaml
        cfg_path = get_config_path()
        data = {}
        if cfg_path.exists():
            with open(cfg_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
        k, _, v = args.kv.partition("=")
        # Support key.sub.sub 形式
        parts = k.strip().split(".")
        cur = data
        for p in parts[:-1]:
            cur = cur.setdefault(p, {})
        # 类型推断
        if v.lower() in ("true", "false"):
            v_val = v.lower() == "true"
        elif v.lstrip("-").isdigit():
            v_val = int(v)
        else:
            try:
                v_val = float(v)
            except ValueError:
                v_val = v
        cur[parts[-1]] = v_val
        with open(cfg_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(data, f, allow_unicode=True, default_flow_style=False)
        print(f"✓ Set {k} = {v_val!r} → {cfg_path}")
        return 0

    print(f"Unknown subcommand: {sub}")
    return 1


def _cmd_doctor(args) -> int:
    """自检：Python 版本/依赖/LLM 连通性/目录权限"""
    from arh.core.paths import (
        get_arh_home, get_data_dir, get_logs_dir, get_config_path,
        get_env_path, is_legacy_mode, display_home,
    )
    import platform

    print(f"🩺 ARH Doctor")
    print(f"─" * 60)

    ok_count = 0
    fail_count = 0

    def check(name: str, ok: bool, hint: str = ""):
        nonlocal ok_count, fail_count
        if ok:
            print(f"  ✓ {name}")
            ok_count += 1
        else:
            print(f"  ✗ {name}")
            if hint:
                print(f"      → {hint}")
            fail_count += 1

    # Python
    print("\n[Python]")
    py_ok = sys.version_info >= (3, 10)
    check(f"Python {platform.python_version()}", py_ok,
          "推荐 3.11+；旧版本可能不兼容某些依赖")

    # 依赖
    print("\n[Dependencies]")
    for pkg in ("openai", "httpx", "yaml", "sqlalchemy", "rich", "prompt_toolkit", "pydantic"):
        try:
            __import__(pkg)
            check(f"{pkg} ed安装", True)
        except ImportError:
            check(f"{pkg} not installed", False, f"pip install {pkg}")

    # 目录
    print(f"\n[Directories] (ARH_HOME = {display_home()})")
    if is_legacy_mode():
        print(f"  ℹ Currently in legacy repo-local mode (data/ found under cwd)")
        print(f"    Recommended command: arh migrate-home to move to ~/.arh")
    else:
        print(f"  ℹ Currently using ~/.arh mode")

    # 先确保基础目录ed存在（HOME 本身可能还没创建）
    home = get_arh_home()
    try:
        home.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

    check(f"HOME 可写: {home}", home.exists() and os.access(home, os.W_OK))
    check(f"data/ 可写: {get_data_dir()}", os.access(get_data_dir(), os.W_OK))
    check(f"logs/ 可写: {get_logs_dir()}", os.access(get_logs_dir(), os.W_OK))

    # 配置
    print("\n[Config]")
    cfg_path = get_config_path()
    check(f"config.yaml 存在: {cfg_path}", cfg_path.exists(),
          "Run `arh config edit` to create")

    env_path = get_env_path()
    if env_path.exists():
        check(f".env 存在: {env_path}", True)
    else:
        print(f"  ℹ .env does not exist (optional, used to store sensitive keys)")

    # LLM
    print("\n[LLM]")
    try:
        from arh.core.config import get_config
        c = get_config()
        has_key = bool(c.llm.api_key) or bool(os.environ.get("ARH_LLM_API_KEY"))
        check(f"LLM provider = {c.llm.provider}, model = {c.llm.model}", True)
        check("LLM API key ed配置", has_key,
              "在 .env 中设置 ARH_LLM_API_KEY 或在 config.yaml 的 llm.api_key 配置")
    except Exception as e:
        check(f"配置加载Failed: {e}", False)

    print(f"\n{'─' * 60}")
    print(f"Result: {ok_count} passed · {fail_count} Failed")
    return 0 if fail_count == 0 else 1


def _cmd_backup(args) -> int:
    """arh backup [--output FILE] — 打包 ~/.arh 为 tar.gz"""
    from arh.core.paths import get_arh_home
    import tarfile
    from datetime import datetime

    home = get_arh_home()
    if not home.exists():
        print(f"✗ ARH_HOME does not exist: {home}")
        return 1

    output = args.output or f"arh-backup-{datetime.now().strftime('%Y%m%d_%H%M%S')}.tar.gz"

    # 排除可再生的目录（缓存、sandboxes、node_modules 等）
    exclude_dirs = {"cache", "node_modules", "__pycache__", ".git", "venv", ".venv"}

    def _filter(tarinfo):
        parts = Path(tarinfo.name).parts
        if any(p in exclude_dirs for p in parts):
            return None
        return tarinfo

    print(f"📦 Packing {home} → {output}...")
    with tarfile.open(output, "w:gz") as tar:
        tar.add(str(home), arcname="arh", filter=_filter)

    size_mb = Path(output).stat().st_size / (1024 * 1024)
    print(f"✓ Backup complete: {output} ({size_mb:.1f} MB)")
    print(f"  Restore command：tar xzf {output} -C ~/  # extract to ~/.arh")
    return 0


def _cmd_migrate_home(args) -> int:
    """arh migrate-home — 把 legacy repo-local data/ 搬到 ~/.arh/"""
    import shutil
    from arh.core.paths import get_arh_home, is_legacy_mode

    if not is_legacy_mode():
        print("ℹ Currently using ~/.arh mode, migration not needed")
        return 0

    src = Path.cwd()
    dst = Path.home() / ".arh"
    print(f"📦 Migrating {src}/{{data,logs}} → {dst}/")

    if dst.exists() and any(dst.iterdir()):
        resp = input(f"⚠ {dst} ed存在且非空。合并还是Abort？(merge/abort) [abort]: ").strip().lower()
        if resp != "merge":
            print("edAbort")
            return 1

    dst.mkdir(parents=True, exist_ok=True)

    migrated = []
    for sub in ("data", "logs"):
        src_sub = src / sub
        if src_sub.exists():
            dst_sub = dst / sub
            if dst_sub.exists():
                # 合并：复制每个子项
                for item in src_sub.iterdir():
                    target = dst_sub / item.name
                    if target.exists():
                        print(f"  跳过（目标ed存在）: {item.name}")
                        continue
                    if item.is_dir():
                        shutil.copytree(item, target)
                    else:
                        shutil.copy2(item, target)
            else:
                shutil.copytree(src_sub, dst_sub)
            migrated.append(sub)

    # 移动 config.yaml 如果 dst 没有
    src_cfg = src / "config.yaml"
    dst_cfg = dst / "config.yaml"
    if src_cfg.exists() and not dst_cfg.exists():
        shutil.copy2(src_cfg, dst_cfg)
        migrated.append("config.yaml")

    if migrated:
        print(f"✓ edMigrating: {', '.join(migrated)}")
        print(f"  Next startup will read from {dst} read data")
        print(f"  To rollback, rename {dst} or set ARH_HOME={src} to override")
    else:
        print("ℹ No content found needing migration")
    return 0


def _cmd_skills(args) -> int:
    """arh skills [list|path]"""
    sub = args.action or "list"
    if sub == "path":
        from arh.core.paths import get_skills_user_dir
        print(get_skills_user_dir())
        return 0
    if sub == "list":
        # 加载 skills 并列出
        try:
            from arh.skills.loader import skill_loader
            skill_loader.load_builtin()
            try:
                from arh.runtime.skill_extractor import get_extractor
                get_extractor().load_learned_skills(skill_loader)
            except Exception:
                pass
            names = sorted(skill_loader.list_skills())
            print(f"Total {len(names)} skills")
            for n in names:
                s = skill_loader.get(n)
                tag = "🧠" if "learned" in (getattr(s, "file_path", "") or "") else "⚡"
                print(f"  {tag} {n:<30} {(s.description or '')[:60]}")
        except Exception as e:
            print(f"✗ Listing failed: {e}")
            return 1
        return 0
    print(f"Unknown skills subcommand: {sub}")
    return 1


def _cmd_version(args) -> int:
    print(f"ARH v{ARH_VERSION}")
    return 0


def _cmd_home(args) -> int:
    """arh home — 打印 ARH_HOME 路径"""
    from arh.core.paths import get_arh_home, is_legacy_mode
    print(get_arh_home())
    if is_legacy_mode():
        print("(legacy repo-local mode)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="arh",
        description="ARH — AI Research Helper (Self-Driving Research Agent)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"arh {ARH_VERSION}")
    sub = parser.add_subparsers(dest="cmd", metavar="<command>")

    # chat
    p_chat = sub.add_parser("chat", help="交互式对话（默认）")
    p_chat.add_argument("-c", "--config", default="", help="指定 config.yaml 路径")
    p_chat.add_argument(
        "--resume", "-r", default="",
        help="恢复指定 session_id 的旧会话（默认每次启动 = 全新 session）；"
             "格式形如 '20260427_103045_a1b2c3'，可通过 /sessions 查看",
    )
    p_chat.set_defaults(func=_cmd_chat)

    # config
    p_cfg = sub.add_parser("config", help="查看/修改配置")
    p_cfg.add_argument("action", nargs="?", choices=["show", "edit", "set", "path"], default="show")
    p_cfg.add_argument("kv", nargs="?", help="用于 set: key=value")
    p_cfg.set_defaults(func=_cmd_config)

    # doctor
    p_doc = sub.add_parser("doctor", help="自检：Python/依赖/目录/LLM")
    p_doc.set_defaults(func=_cmd_doctor)

    # backup
    p_bk = sub.add_parser("backup", help="打包 ARH_HOME 为 tar.gz")
    p_bk.add_argument("-o", "--output", help="输出文件名")
    p_bk.set_defaults(func=_cmd_backup)

    # migrate-home
    p_mig = sub.add_parser("migrate-home", help="把 repo-local data/ 搬到 ~/.arh/")
    p_mig.set_defaults(func=_cmd_migrate_home)

    # skills
    p_sk = sub.add_parser("skills", help="列出ed加载 skill")
    p_sk.add_argument("action", nargs="?", choices=["list", "path"], default="list")
    p_sk.set_defaults(func=_cmd_skills)

    # version
    p_v = sub.add_parser("version", help="Display版本")
    p_v.set_defaults(func=_cmd_version)

    # home
    p_h = sub.add_parser("home", help="打印 ARH_HOME 路径")
    p_h.set_defaults(func=_cmd_home)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.cmd is None:
        # 无子命令 → 默认 chat
        args.cmd = "chat"
        args.config = ""
        args.resume = ""
        args.func = _cmd_chat

    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
