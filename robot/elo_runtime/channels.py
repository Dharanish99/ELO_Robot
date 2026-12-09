"""Bounded process channels used by live workers and replay alike."""
import queue
import os
from pathlib import Path


def latest_put(channel, value):
    try:
        channel.put_nowait(value)
        return True
    except queue.Full:
        try:
            channel.get_nowait()
        except queue.Empty:
            pass
        try:
            channel.put_nowait(value)
            return True
        except queue.Full:
            return False


def drain(channel, limit=64):
    result = []
    for _ in range(limit):
        try:
            result.append(channel.get_nowait())
        except queue.Empty:
            break
    return result


def rss_bytes(pid=None):
    try:
        return int(Path(f'/proc/{pid or "self"}/statm').read_text().split()[1]) * os.sysconf('SC_PAGE_SIZE')
    except (OSError, ValueError, IndexError, AttributeError):
        return None
