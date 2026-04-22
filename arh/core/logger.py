"""
日志系统模块

参考 AstrBot 的双处理器设计，支持控制台输出和文件输出。
"""

import logging
import os
from typing import Optional


def setup_logger(
    name: str = "arh",
    level: int = logging.INFO,
    log_dir: str = "logs",
    log_file: str = "arh.log",
) -> logging.Logger:
    """配置日志系统

    Args:
        name: 日志器名称
        level: 日志级别
        log_dir: 日志文件目录
        log_file: 日志文件名

    Returns:
        配置好的 Logger 实例
    """
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    logger.setLevel(level)
    log_format = "%(asctime)s - %(levelname)s - %(name)s - %(message)s"
    formatter = logging.Formatter(log_format)

    # 控制台处理器
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.setLevel(level)
    logger.addHandler(console_handler)

    # 文件处理器
    os.makedirs(log_dir, exist_ok=True)
    file_handler = logging.FileHandler(
        os.path.join(log_dir, log_file), encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.INFO)
    logger.addHandler(file_handler)

    return logger


def get_logger(name: str = "arh") -> logging.Logger:
    """获取日志器"""
    return logging.getLogger(name)
