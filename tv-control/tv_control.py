# -*- coding: utf-8 -*-
"""
Управление ТВ-приставкой с ПК — настольное приложение (без браузера).

Что умеет:
  * искать ТВ и приставки в локальной сети (SSDP + mDNS);
  * Android TV / Google TV / Fire TV: пульт через adb и показ экрана в отдельном
    окне через scrcpy (adb и scrcpy встроены в exe);
  * Samsung Tizen и LG webOS: пульт по сети.

Запуск из исходников:
    pip install -r requirements.txt
    python tv_control.py
"""

import concurrent.futures
import os
import subprocess
import sys

from PySide6.QtCore import Qt, QObject, Signal
from PySide6.QtWidgets import (
    QApplication,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

import discovery
import remotes

APP_TITLE = "Управление ТВ-приставкой"
VERSION = "2.0"
SUPPORTED_TYPES = {"android", "samsung", "lg"}
TYPE_NAMES = {
    "android": "Android TV / Fire TV",
    "samsung": "Samsung (Tizen)",
    "lg": "LG (webOS)",
    "apple": "Apple TV",
    "unknown": "неизвестно",
}

# Кнопки пульта: (подпись, код кнопки в remotes.py)
REMOTE_LAYOUT = [
    [None, ("▲", "up"), None],
    [("◀", "left"), ("OK", "ok"), ("▶", "right")],
    [None, ("▼", "down"), None],
]
REMOTE_ROW2 = [("Назад", "back"), ("Домой", "home"), ("Меню", "menu")]
REMOTE_ROW3 = [("Громкость +", "volume_up"), ("Громкость −", "volume_down"), ("Без звука", "mute")]
REMOTE_ROW4 = [("▶ / ⏸", "play_pause"), ("Стоп", "stop"), ("Питание", "power")]

# Клавиши компьютера -> кнопки пульта (питание специально не на клавиатуре).
KEY_MAP = {
    Qt.Key.Key_Up: "up",
    Qt.Key.Key_Down: "down",
    Qt.Key.Key_Left: "left",
    Qt.Key.Key_Right: "right",
    Qt.Key.Key_Return: "ok",
    Qt.Key.Key_Enter: "ok",
    Qt.Key.Key_Backspace: "back",
    Qt.Key.Key_Escape: "home",
    Qt.Key.Key_Space: "play_pause",
    Qt.Key.Key_Plus: "volume_up",
    Qt.Key.Key_Equal: "volume_up",
    Qt.Key.Key_Minus: "volume_down",
    Qt.Key.Key_M: "mute",
}


KEY_MAP = {int(k): v for k, v in KEY_MAP.items()}  # int-ключи: event.key() возвращает int


def device_title(d):
    return d.get("friendly_name") or d.get("model") or d.get("name") or d.get("ip", "—")


class Bridge(QObject):
    """Передаёт результаты фоновых задач обратно в окно (в потоке GUI)."""

    done = Signal(object, object)  # (callback, (exception | None, value))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_TITLE} {VERSION}")
        self.resize(980, 640)

        self.devices = []
        self.selected = None      # выбранное в списке устройство
        self.remote = None        # активное подключение к пульту
        self.connected_device = None
        self.scrcpy_proc = None

        self.bridge = Bridge()
        self.bridge.done.connect(self._on_done)
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        # Команды пульта идут по одной и по порядку.
        self.key_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)

        self._build_ui()
        self._update_tools_status()
        self._update_controls()
        self.log("Нажмите «Найти устройства», чтобы искать ТВ и приставки в сети.")

    # ---------- интерфейс ----------

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        main = QVBoxLayout(root)

        top = QHBoxLayout()
        self.btn_scan = QPushButton("Найти устройства")
        self.btn_scan.clicked.connect(self.on_scan)
        self.scan_status = QLabel("")
        top.addWidget(self.btn_scan)
        top.addWidget(self.scan_status, 1)
        main.addLayout(top)

        body = QHBoxLayout()
        main.addLayout(body, 1)

        # Левая часть: список устройств
        left = QVBoxLayout()
        left.addWidget(QLabel("Найденные устройства:"))
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self.on_select)
        left.addWidget(self.list, 1)
        body.addLayout(left, 1)

        # Правая часть: устройство и пульт
        right = QVBoxLayout()
        body.addLayout(right, 1)

        info_box = QGroupBox("Устройство")
        info = QVBoxLayout(info_box)
        self.dev_name = QLabel("Не выбрано")
        self.dev_name.setStyleSheet("font-size: 16px; font-weight: bold;")
        self.dev_meta = QLabel("")
        self.conn_status = QLabel("")
        info.addWidget(self.dev_name)
        info.addWidget(self.dev_meta)
        info.addWidget(self.conn_status)
        row = QHBoxLayout()
        self.btn_connect = QPushButton("Подключить")
        self.btn_connect.clicked.connect(self.on_connect)
        self.btn_disconnect = QPushButton("Отключить")
        self.btn_disconnect.clicked.connect(self.on_disconnect)
        self.btn_screen = QPushButton("Показать экран (scrcpy)")
        self.btn_screen.clicked.connect(self.on_open_screen)
        row.addWidget(self.btn_connect)
        row.addWidget(self.btn_disconnect)
        row.addWidget(self.btn_screen)
        info.addLayout(row)
        right.addWidget(info_box)

        remote_box = QGroupBox("Пульт")
        rl = QVBoxLayout(remote_box)
        grid = QGridLayout()
        self.remote_buttons = []
        for r, row_items in enumerate(REMOTE_LAYOUT):
            for c, item in enumerate(row_items):
                if item is None:
                    continue
                label, key = item
                grid.addWidget(self._remote_button(label, key, big=True), r, c)
        rl.addLayout(grid)
        for items in (REMOTE_ROW2, REMOTE_ROW3, REMOTE_ROW4):
            h = QHBoxLayout()
            for label, key in items:
                h.addWidget(self._remote_button(label, key))
            rl.addLayout(h)
        hint = QLabel("Клавиши: стрелки, Enter (OK), Backspace (назад), Esc (домой), "
                      "пробел (пауза), + / − (громкость), M (без звука).")
        hint.setWordWrap(True)
        rl.addWidget(hint)
        right.addWidget(remote_box, 1)

        # Внизу: журнал
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(500)
        self.log_view.setMaximumHeight(140)
        main.addWidget(self.log_view)

        self.tools_label = QLabel("")
        main.addWidget(self.tools_label)

    def _remote_button(self, label, key, big=False):
        btn = QPushButton(label)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # клавиши попадают в окно, а не в кнопку
        btn.setMinimumHeight(48 if big else 34)
        btn.clicked.connect(lambda _=False, k=key: self.send_key(k))
        self.remote_buttons.append(btn)
        return btn

    def log(self, text):
        self.log_view.appendPlainText(text)

    def _update_tools_status(self):
        def where(name):
            path = remotes.bundled_tool(name)
            if path:
                return "встроен"
            return "найден в системе" if remotes.find_tool(name) else "не найден"
        self.tools_label.setText(f"adb: {where('adb')}   ·   scrcpy: {where('scrcpy')}")

    def _update_controls(self):
        connected = self.remote is not None
        has_sel = self.selected is not None
        supported = has_sel and self.selected.get("type") in SUPPORTED_TYPES
        self.btn_connect.setEnabled(supported and not connected)
        self.btn_disconnect.setEnabled(connected)
        self.btn_screen.setEnabled(
            has_sel and self.selected.get("type") == "android" and remotes.find_tool("scrcpy") is not None
        )
        for b in self.remote_buttons:
            b.setEnabled(connected)

        if not has_sel:
            self.dev_name.setText("Не выбрано")
            self.dev_meta.setText("Выберите устройство в списке слева.")
        else:
            d = self.selected
            self.dev_name.setText(device_title(d))
            self.dev_meta.setText(f"{d.get('ip', '')} · {TYPE_NAMES.get(d.get('type'), 'неизвестно')}")
        if connected:
            self.conn_status.setText(f"Подключено: {self.connected_device.get('ip')}")
            self.conn_status.setStyleSheet("color: #2e7d32;")
        elif has_sel and not supported:
            self.conn_status.setText("Управление этим типом устройства не поддерживается.")
            self.conn_status.setStyleSheet("color: #c62828;")
        else:
            self.conn_status.setText("Не подключено")
            self.conn_status.setStyleSheet("")

    # ---------- фоновые задачи ----------

    def _submit(self, pool, fn, *args, callback=None):
        fut = pool.submit(fn, *args)

        def finished(f):
            exc = f.exception()
            value = None if exc else f.result()
            if callback is not None:
                self.bridge.done.emit(callback, (exc, value))

        fut.add_done_callback(finished)
        return fut

    def _on_done(self, callback, payload):
        exc, value = payload
        callback(exc, value)

    # ---------- действия ----------

    def on_scan(self):
        self.btn_scan.setEnabled(False)
        self.scan_status.setText("Сканирую сеть…")
        self.log("Сканирую сеть (SSDP + mDNS), это занимает несколько секунд…")
        self._submit(self.pool, discovery.scan_all, callback=self._on_scan_done)

    def _on_scan_done(self, exc, devices):
        self.btn_scan.setEnabled(True)
        if exc is not None:
            self.scan_status.setText("Ошибка сканирования")
            self.log(f"Ошибка сканирования: {exc}")
            return
        self.devices = devices or []
        self.list.clear()
        for d in self.devices:
            text = f"{device_title(d)}\n{d.get('ip', '')} · {TYPE_NAMES.get(d.get('type'), 'неизвестно')}"
            item = QListWidgetItem(text)
            self.list.addItem(item)
        if self.devices:
            self.scan_status.setText(f"Найдено устройств: {len(self.devices)}")
            self.log(f"Найдено устройств: {len(self.devices)}. Выберите нужное в списке.")
        else:
            self.scan_status.setText("Устройства не найдены")
            self.log("Устройства не найдены. Проверьте, что ПК и приставка в одной сети, "
                     "и включена отладка (см. README).")
        self.selected = None
        self._update_controls()

    def on_select(self, current, _previous):
        row = self.list.row(current) if current is not None else -1
        self.selected = self.devices[row] if 0 <= row < len(self.devices) else None
        self._update_controls()

    def on_connect(self):
        if self.selected is None:
            return
        d = dict(self.selected)
        self.btn_connect.setEnabled(False)
        self.log(f"Подключаюсь к {d.get('ip')} ({TYPE_NAMES.get(d.get('type'), '?')})…")
        if self.remote is not None:
            self._close_remote(self.remote)
            self.remote = None

        def work():
            r = remotes.make_remote(d)
            r.connect()
            return r

        self._submit(self.pool, work, callback=lambda exc, r: self._after_connect(d, exc, r))

    def _after_connect(self, d, exc, remote):
        if exc is not None:
            self.log(f"Ошибка подключения: {exc}")
            if d.get("type") == "android":
                self.log("Проверьте: на приставке включена «Отладка по сети», "
                         "и на экране ТВ подтверждён запрос отладки.")
            self._update_controls()
            return
        self.remote = remote
        self.connected_device = d
        self.log(f"Подключено: {d.get('ip')}")
        if d.get("type") == "lg":
            self.log("Если на ТВ появился запрос — подтвердите сопряжение.")
        self._update_controls()

    def on_disconnect(self):
        if self.remote is None:
            return
        remote = self.remote
        self.remote = None
        self.connected_device = None
        self._close_remote(remote)
        self.log("Отключено.")
        self._update_controls()

    def _close_remote(self, remote):
        close = getattr(remote, "close", None) or getattr(remote, "disconnect", None)
        if close:
            self._submit(self.pool, close)

    def send_key(self, key):
        if self.remote is None:
            self.log("Сначала нажмите «Подключить».")
            return
        self.key_pool.submit(self._send_key_now, self.remote, key)

    def _send_key_now(self, remote, key):
        try:
            remote.key(key)
        except Exception as e:  # ошибка выводится в журнал из потока GUI
            self.bridge.done.emit(lambda _e, _v, msg=f"Ошибка кнопки «{key}»: {e}": self.log(msg), (None, None))

    def on_open_screen(self):
        d = self.selected
        if d is None or d.get("type") != "android":
            return
        scrcpy = remotes.find_tool("scrcpy")
        if not scrcpy:
            self.log("scrcpy не найден. Пересоберите приложение или установите scrcpy.")
            return
        env = os.environ.copy()
        adb = remotes.find_tool("adb")
        if adb:
            env["ADB"] = adb  # scrcpy использует этот adb
        cmd = [scrcpy, f"--tcpip={d.get('ip')}:5555", "--window-title", f"Приставка {d.get('ip')}"]
        self.log("Запускаю показ экрана… Подтвердите запрос отладки на экране ТВ, если он появится.")
        self._submit(self.pool, self._start_scrcpy, cmd, env,
                     callback=self._after_scrcpy)

    def _start_scrcpy(self, cmd, env):
        return subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, **remotes.quiet_kwargs())

    def _after_scrcpy(self, exc, proc):
        if exc is not None:
            self.log(f"Не удалось запустить scrcpy: {exc}")
            return
        self.scrcpy_proc = proc
        self.log("Окно экрана открыто. Управление мышью и клавиатурой идёт в окне scrcpy.")

    # ---------- клавиатура и закрытие ----------

    def keyPressEvent(self, event):
        key = KEY_MAP.get(int(event.key()))
        if key and self.remote is not None and not event.isAutoRepeat():
            self.send_key(key)
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        if self.remote is not None:
            try:
                close = getattr(self.remote, "close", None) or getattr(self.remote, "disconnect", None)
                if close:
                    close()
            except Exception:
                pass
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.key_pool.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)


def selftest(report_path=None):
    """
    Проверка сборки без показа окна (для CI): окно создаётся, adb и scrcpy встроены,
    список устройств и кнопки работают. Результат пишется в report_path (exe без консоли).
    """
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    lines = []
    code = 0

    def check(name, ok, code_if_fail):
        nonlocal code
        lines.append(("OK   " if ok else "FAIL ") + name)
        if not ok and code == 0:
            code = code_if_fail

    app = QApplication(sys.argv)
    try:
        win = MainWindow()
    except Exception as e:
        lines.append(f"FAIL создание окна: {e}")
        code = 1
    else:
        check("adb встроен", remotes.bundled_tool("adb") is not None, 2)
        check("scrcpy встроен", remotes.bundled_tool("scrcpy") is not None, 3)
        fake = [{"ip": "192.168.1.50", "type": "android", "friendly_name": "Test TV",
                 "name": "test", "port": None},
                {"ip": "192.168.1.60", "type": "apple", "name": "apple"}]
        win._on_scan_done(None, fake)
        check("список устройств заполнен", win.list.count() == 2, 4)
        win.list.setCurrentRow(0)
        check("выбор приставки", win.selected is not None and win.selected["ip"] == "192.168.1.50", 4)
        check("кнопка Подключить доступна для Android", win.btn_connect.isEnabled(), 4)
        check("кнопка экрана доступна для Android", win.btn_screen.isEnabled(), 4)
        check("кнопки пульта выключены без подключения",
              all(not b.isEnabled() for b in win.remote_buttons), 4)
        win.list.setCurrentRow(1)
        check("Apple TV: подключение не предлагается", not win.btn_connect.isEnabled(), 4)
        check("KEY_MAP содержит стрелки и OK",
              KEY_MAP.get(int(Qt.Key.Key_Up)) == "up" and KEY_MAP.get(int(Qt.Key.Key_Return)) == "ok", 4)
        win.close()

    if report_path:
        try:
            with open(report_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + f"\nRESULT {code}\n")
        except OSError:
            pass
    return code


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--version" in argv:
        print(VERSION)
        return 0
    if "--selftest" in argv:
        i = argv.index("--selftest")
        report = argv[i + 1] if i + 1 < len(argv) else None
        return selftest(report)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
