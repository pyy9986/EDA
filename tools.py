#!/usr/bin/env python3
"""tools.py —— 本机工具路径解析（tools.env > 环境变量 > 默认值）。

发布包里只带 tools.env.example；把实际路径填进同目录的 tools.env 即可。
用环境变量 TOOLS_ENV 可指向别的配置文件。
"""

import os

_HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS_ENV = os.environ.get("TOOLS_ENV", os.path.join(_HERE, "tools.env"))


def load(path: str = None) -> dict:
    """解析 KEY=VALUE 形式的 tools.env（跳过注释/空行）。"""
    env = {}
    p = path or TOOLS_ENV
    if not os.path.isfile(p):
        return env
    with open(p, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            env[key.strip()] = val.strip()
    return env


def get(key: str, default: str = "") -> str:
    """tools.env 里有就优先用，否则回退到环境变量，再否则 default。"""
    val = load().get(key, "")
    if val:
        return val
    return os.environ.get(key, default)


def posix_path(path: str) -> str:
    """把 Windows 反斜杠转换为正斜杠，供 yosys/iverilog 脚本与宏参数安全使用。"""
    return path.replace("\\", "/")


def yosys_env(yosys_bin: str = "", tmp_dir: str = "") -> dict:
    """构造运行 yosys 时的环境变量（Windows OSS CAD Suite 需将 bin/lib 前置到 PATH）。

    当传入 `tmp_dir` 时，将 TEMP/TMP 隔离到该私有目录，防止并发 Yosys/ABC
    共享系统临时目录引发 BLIF/脚本文件碰撞。
    """
    env = os.environ.copy()
    if not yosys_bin:
        yosys_bin = get("YOSYS_BIN")
    if os.name == "nt" and yosys_bin:
        bin_dir = os.path.dirname(os.path.abspath(yosys_bin))
        lib_dir = os.path.normpath(os.path.join(bin_dir, "..", "lib"))
        extra = [p for p in (bin_dir, lib_dir) if os.path.isdir(p)]
        if extra:
            env["PATH"] = os.pathsep.join(extra) + os.pathsep + env.get("PATH", "")
    if tmp_dir:
        abs_tmp = os.path.abspath(tmp_dir)
        os.makedirs(abs_tmp, exist_ok=True)
        env["TEMP"] = abs_tmp
        env["TMP"] = abs_tmp
    return env
