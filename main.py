"""
ARH - AI Research Helper entry point

Recommended usage (after installation):
    pip install -e .
    arh              # default = arh chat
    arh chat         # interactive conversation
    arh config edit  # edit configuration
    arh doctor       # self-check

Can also be used without installation:
    python main.py              # = default chat
    python main.py chat          # same as above
    python main.py config show   # view configuration
    python main.py doctor        # self-check
"""

import sys


# 识别新 CLI 子命令
_CLI_COMMANDS = {
    "chat", "config", "doctor", "backup", "migrate-home",
    "skills", "version", "home",
    "-h", "--help", "--version",
}


if __name__ == "__main__":
    # 有子命令 → 走新 CLI
    if len(sys.argv) > 1 and sys.argv[1] in _CLI_COMMANDS:
        from arh.cli_entry import main as _cli_main
        sys.exit(_cli_main())
    # 无参数 → 默认 chat；老用法 `python main.py <config.yaml>` 仍兼容
    from arh.cli_entry import main as _cli_main
    sys.exit(_cli_main())
