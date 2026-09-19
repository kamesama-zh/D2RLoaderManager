# -*- coding: utf-8 -*-
"""端口探测工具（给 exe 验收与冷启动计时共用）。

为什么不用串行扫描：本机对"关闭端口"的 connect 不会立刻返回 RST，
而是等满超时（实测 0.2s/端口）——串行扫 41 个端口要 8.5s，
会把"冷启动耗时"整体污染成扫描自身的开销（实测过，两形态都 8.6s，纯属假象）。
改成并发扫描后，一次全范围扫描约等于单次超时。
"""
import socket
from concurrent.futures import ThreadPoolExecutor

PORT_START = 17260
PORT_END = 17301
_PORTS = range(PORT_START, PORT_END)


def is_open(port, timeout=0.25):
    with socket.socket() as s:
        s.settimeout(timeout)
        return s.connect_ex(("127.0.0.1", port)) == 0


def open_ports(timeout=0.25):
    """并发探测整个端口段，返回当前在监听且 accept 的端口列表。"""
    with ThreadPoolExecutor(max_workers=PORT_END - PORT_START) as ex:
        res = list(ex.map(lambda p: p if is_open(p, timeout) else None, _PORTS))
    return [p for p in res if p is not None]


def wait_ports_closed(timeout=20):
    """等所有候选端口停止响应，返回是否已全部关闭。"""
    import time
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not open_ports():
            return True
        time.sleep(0.2)
    return False
