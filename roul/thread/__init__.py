import time
import roul
import threading
from datetime import datetime
from typing import Callable

_active_schedulers = {}
_lock = threading.Lock()

def _periodic_worker(task_id: str, interval: float, func: Callable, stop_event: threading.Event, args: tuple, kwargs: dict) -> None:
    start_time = time.monotonic()

    try:
        while not stop_event.is_set():
            try:
                func(*args, **kwargs)
            except Exception as e:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] An error occurred in the worker: {e}")
                if roul.DEBUG:
                    raise

            if stop_event.is_set():
                break

            elapsed = time.monotonic() - start_time
            sleep_time = interval - (elapsed % interval)

            stop_event.wait(sleep_time)
    finally:
        with _lock:
            if _active_schedulers.get(task_id, {}).get("event") is stop_event:
                _active_schedulers.pop(task_id)

def start(task_id: str, interval: float, func: Callable, *args, **kwargs):
    if not isinstance(task_id, str) or not task_id:
        print("Error: task_id must be a non-empty string.")
        return False

    if isinstance(interval, bool) or not isinstance(interval, (int, float)) or not 0 < interval <= threading.TIMEOUT_MAX:
        print(f"Error: interval must be a finite positive number no greater than {threading.TIMEOUT_MAX}.")
        return False

    with _lock:
        if task_id in _active_schedulers:
            print(f"Error: Task '{task_id}' is already running.")
            return False

        stop_event = threading.Event()
        thread = threading.Thread(
            target=_periodic_worker,
            args=(task_id, interval, func, stop_event, args, kwargs),
            daemon=True
        )
        _active_schedulers[task_id] = {'thread': thread, 'event': stop_event}
        try:
            thread.start()
        except Exception:
            _active_schedulers.pop(task_id)
            raise
        print(f"[{datetime.now().strftime('%H:%M:%S')}] Task '{task_id}' started (interval: {interval}s)")
        return True

def stop(task_id: str):
    with _lock:
        if task_id not in _active_schedulers:
            print(f"Error: Task '{task_id}' not found.")
            return False
        
        scheduler_info = _active_schedulers.pop(task_id)

    scheduler_info['event'].set()
    if scheduler_info['thread'] is not threading.current_thread():
        scheduler_info['thread'].join()
    print(f"[{datetime.now().strftime('%H:%M:%S')}] Task '{task_id}' has been stopped.")
    return True

def stop_all():
    task_ids = get_running_tasks()
    if not task_ids:
        return
        
    print(f"Stopping all scheduler tasks: {task_ids}")
    for task_id in task_ids:
        stop(task_id)

def get_running_tasks():
    with _lock:
        return list(_active_schedulers.keys())
