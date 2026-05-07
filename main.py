"""
ARH - AI Research Helper 项目入口

推荐用法（安装后）：
    pip install -e .
    arh              # 默认 = arh chat
    arh chat         # 交互式对话
    arh config edit  # 编辑配置
    arh doctor       # 自检

未安装时也能用：
    python main.py              # = 默认 chat
    python main.py chat          # 同上
    python main.py config show   # 查看配置
    python main.py doctor        # 自检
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
