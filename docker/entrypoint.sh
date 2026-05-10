#!/bin/bash
# ARH Docker/Podman entrypoint — 参考 hermes docker/entrypoint.sh
#
# 职责：
# 1. root 启动时 → usermod/gosu 降权到 arh 用户
# 2. 首次启动 → 种子配置文件(.env/config.yaml/SOUL.md)
# 3. 创建数据目录结构
# 4. exec arh "$@"
set -e

ARH_HOME="${ARH_HOME:-/opt/data}"
INSTALL_DIR="/opt/arh"

# --- 权限降级 (gosu) ---
# Docker 默认以 root 启动，需降权到 arh 用户运行
if [ "$(id -u)" = "0" ]; then
    # 按 HERMES_UID/GID 模式：允许宿主机 UID 映射
    if [ -n "$ARH_UID" ] && [ "$ARH_UID" != "$(id -u arh)" ]; then
        echo "Changing arh UID to $ARH_UID"
        usermod -u "$ARH_UID" arh
    fi

    if [ -n "$ARH_GID" ] && [ "$ARH_GID" != "$(id -g arh)" ]; then
        echo "Changing arh GID to $ARH_GID"
        groupmod -o -g "$ARH_GID" arh 2>/dev/null || true
    fi

    # 修复数据卷权限
    actual_arh_uid=$(id -u arh)
    needs_chown=false
    if [ -n "$ARH_UID" ] && [ "$ARH_UID" != "10000" ]; then
        needs_chown=true
    elif [ "$(stat -c %u "$ARH_HOME" 2>/dev/null)" != "$actual_arh_uid" ]; then
        needs_chown=true
    fi
    if [ "$needs_chown" = true ]; then
        echo "Fixing ownership of $ARH_HOME to arh ($actual_arh_uid)"
        chown -R arh:arh "$ARH_HOME" 2>/dev/null || \
            echo "Warning: chown failed (rootless container?) — continuing anyway"
    fi

    # 确保 config.yaml 可读
    if [ -f "$ARH_HOME/config.yaml" ]; then
        chown arh:arh "$ARH_HOME/config.yaml" 2>/dev/null || true
        chmod 640 "$ARH_HOME/config.yaml" 2>/dev/null || true
    fi

    echo "Dropping root privileges"
    exec gosu arh "$0" "$@"
fi

# --- 以下以 arh 用户运行 ---

# 创建数据目录结构
# 参考 arh/core/paths.py 的 ensure_structure()
mkdir -p "$ARH_HOME"/{data,logs,skills,skills/learned,hooks,cron,cache,sessions}

# 种子配置文件 — 仅首次启动时复制（已存在则跳过，保护用户修改）

# .env
if [ ! -f "$ARH_HOME/.env" ]; then
    if [ -f "$INSTALL_DIR/.env.example" ]; then
        cp "$INSTALL_DIR/.env.example" "$ARH_HOME/.env"
    else
        # 生成空 .env
        touch "$ARH_HOME/.env"
    fi
fi

# config.yaml
if [ ! -f "$ARH_HOME/config.yaml" ]; then
    if [ -f "$INSTALL_DIR/config.yaml.example" ]; then
        cp "$INSTALL_DIR/config.yaml.example" "$ARH_HOME/config.yaml"
    fi
fi

# SOUL.md
if [ ! -f "$ARH_HOME/SOUL.md" ]; then
    if [ -f "$INSTALL_DIR/docker/SOUL.md" ]; then
        cp "$INSTALL_DIR/docker/SOUL.md" "$ARH_HOME/SOUL.md"
    fi
fi

# --- 命令路由 ---
# docker run <image>                → exec arh (默认 chat)
# docker run <image> chat            → exec arh chat
# docker run <image> gateway run     → exec arh gateway run (未来)
# docker run <image> sleep infinity  → exec sleep infinity
# docker run <image> bash           → exec bash
if [ $# -gt 0 ] && command -v "$1" >/dev/null 2>&1; then
    exec "$@"
fi
exec arh "$@"
