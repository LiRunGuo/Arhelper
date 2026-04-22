"""
ARH - AI Research Helper 项目入口
"""

import asyncio
import sys

from arh.core.app import ARHApp
from arh.core.logger import get_logger


async def main():
    """主入口"""
    config_path = "config.yaml"
    if len(sys.argv) > 1:
        config_path = sys.argv[1]

    app = ARHApp(config_path=config_path)

    try:
        await app.init()
        await app.start()
    except KeyboardInterrupt:
        logger = get_logger("arh")
        logger.info("收到中断信号，正在停止...")
        await app.stop()
    except Exception as e:
        logger = get_logger("arh")
        logger.critical(f"ARH 启动失败: {e}", exc_info=True)
        await app.stop()
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
