"""
SSRF 防护模块

参考 OpenClaw 的 SsrFBlockedError 设计，
验证 URL 安全性，防止 Server-Side Request Forgery 攻击。

阻止的访问目标：
- 回环地址 (127.0.0.0/8)
- 私有网络 (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16)
- 链路本地地址 (169.254.0.0/16)
- 本机地址 (0.0.0.0/8)
- IPv6 回环/本地地址
"""

import ipaddress
import socket
from urllib.parse import urlparse

from arh.tools.base import ToolInputError

# 需要阻止的 IP 网段
BLOCKED_NETWORKS = [
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),       # IPv6 loopback
    ipaddress.ip_network("fc00::/7"),      # IPv6 unique-local
    ipaddress.ip_network("fe80::/10"),     # IPv6 link-local
]

# 允许的主机名（绕过 DNS 解析检查）
ALLOWED_HOSTNAMES = {
    "localhost",  # 开发环境可能需要
}


def validate_url(url: str) -> str:
    """验证 URL 安全性，防止 SSRF 攻击

    Args:
        url: 待验证的 URL

    Returns:
        通过验证的原始 URL

    Raises:
        ToolInputError: URL 不安全或格式错误
    """
    # 解析 URL
    try:
        parsed = urlparse(url)
    except Exception:
        raise ToolInputError(f"URL 格式无效: {url}", param="url")

    # 检查协议
    if parsed.scheme not in ("http", "https"):
        raise ToolInputError(f"不支持的协议: {parsed.scheme}，仅支持 http/https", param="url")

    # 检查主机名
    hostname = parsed.hostname
    if not hostname:
        raise ToolInputError("URL 缺少主机名", param="url")

    # 白名单主机名跳过 DNS 检查
    if hostname.lower() in ALLOWED_HOSTNAMES:
        return url

    # DNS 解析并检查 IP
    try:
        addr_info = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        raise ToolInputError(f"无法解析主机名: {hostname}", param="url")

    for family, _, _, _, sockaddr in addr_info:
        try:
            ip = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            continue
        for blocked in BLOCKED_NETWORKS:
            if ip in blocked:
                raise ToolInputError(
                    f"不允许访问内网地址: {hostname} ({sockaddr[0]})",
                    param="url",
                )

    return url
