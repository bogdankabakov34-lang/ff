#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HDMI Viewer — программа для просмотра сигнала с HDMI-карты захвата
в отдельном окне.

Как это работает:
    У компьютера нет «чистого» HDMI-входа — сигнал попадает на ПК только
    через внешнюю HDMI-карту захвата (USB-коллектор, PCIe-карту и т.п.).
    Такая карта определяется в системе как обычное видеоустройство:
      * Linux    — /dev/video0, /dev/video1, ... (V4L2)
      * Windows  — устройство DirectShow / Media Foundation
      * macOS    — устройство AVFoundation
    Программа открывает это устройство и выводит кадры в отдельное окно.

Зависимости: opencv-python (см. requirements.txt рядом).

Запуск:
    python3 hdmi_viewer.py            # интерактивный выбор устройства
    python3 hdmi_viewer.py --list     # только показать список устройств
    python3 hdmi_viewer.py -d 1       # открыть устройство с индексом 1
    python3 hdmi_viewer.py -d /dev/video2 --mjpeg --width 1920 --height 1080

Управление в окне:
    q / Esc — выход
    f       — полный экран / обычный режим
    s       — сохранить снимок (PNG)
    r       — начать/остановить запись видео (MP4)
    i       — включить/выключить информацию на экране
    h       — подсказка в терминале

Важно про звук: HDMI передаёт и видео, и аудио, но OpenCV захватывает
только видео. Звук с карты захвата обычно выводится как отдельное
аудиоустройство и его можно слушать через обычные средства ОС.
"""

import argparse
import os
import sys
import time
from datetime import datetime

import cv2
import numpy as np


# Имена бэкендов OpenCV -> константа в модуле cv2 (есть не во всех сборках).
_BACKEND_ATTRS = {
    "v4l2": "CAP_V4L2",
    "dshow": "CAP_DSHOW",
    "msmf": "CAP_MSMF",
    "avfoundation": "CAP_AVFOUNDATION",
    "ffmpeg": "CAP_FFMPEG",
    "gstreamer": "CAP_GSTREAMER",
}


def get_backend(name):
    """Вернуть константу бэкенда OpenCV по строковому имени."""
    if name == "auto":
        return cv2.CAP_ANY
    attr = _BACKEND_ATTRS.get(name)
    return getattr(cv2, attr, cv2.CAP_ANY) if attr else cv2.CAP_ANY


def list_devices(max_index=20):
    """
    Перебрать индексы видеоустройств и вернуть те, с которых удаётся
    получить кадр. Возвращает список словарей {index, width, height, fps}.
    """
    found = []
    for index in range(max_index):
        cap = cv2.VideoCapture(index, cv2.CAP_ANY)
        if not cap.isOpened():
            cap.release()
            continue
        try:
            ret, frame = cap.read()
        except cv2.error:
            ret, frame = False, None
        if ret and frame is not None:
            found.append({
                "index": index,
                "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
                "fps": float(cap.get(cv2.CAP_PROP_FPS)),
            })
        cap.release()
    return found


def open_capture(device, backend, width=None, height=None, fps=None, mjpeg=False):
    """
    Открыть источник видео. device — целочисленный индекс, путь к устройству
    (/dev/video0) или путь к файлу/URL. Возвращает объект VideoCapture
    или None при ошибке.
    """
    try:
        cap = cv2.VideoCapture(device, backend)
    except cv2.error:
        return None
    if not cap.isOpened():
        return None

    if mjpeg:
        # MJPEG часто единственный режим, в котором дешёвая карта захвата
        # отдаёт 1080p60. Без флага устройство само выбирает формат.
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    if width:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(width))
    if height:
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(height))
    if fps:
        cap.set(cv2.CAP_PROP_FPS, float(fps))
    return cap


def make_no_signal_frame(width, height):
    """Чёрный кадр с надписью — показывается, когда сигнал пропал."""
    frame = np.zeros((max(height, 10), max(width, 10), 3), dtype=np.uint8)
    text = "НЕТ СИГНАЛА"
    font, scale, thick = cv2.FONT_HERSHEY_SIMPLEX, 1.2, 2
    (tw, th), _ = cv2.getTextSize(text, font, scale, thick)
    x = max((frame.shape[1] - tw) // 2, 0)
    y = max((frame.shape[0] + th) // 2, 0)
    cv2.putText(frame, text, (x, y), font, scale, (0, 0, 255), thick, cv2.LINE_AA)
    hint = "проверьте кабель HDMI и то, что источник включён"
    (tw2, th2), _ = cv2.getTextSize(hint, font, 0.6, 1)
    x2 = max((frame.shape[1] - tw2) // 2, 0)
    cv2.putText(frame, hint, (x2, y + 40), font, 0.6, (200, 200, 200), 1, cv2.LINE_AA)
    return frame


def draw_overlay(frame, width, height, fps, recording):
    """Поверх кадра выводим служебную информацию."""
    lines = [
        f"{width}x{height}   {fps:5.1f} fps",
        "REC" if recording else "",
    ]
    lines = [ln for ln in lines if ln]
    font, scale, thick = cv2.FONT_HERSHEY_SIMPLEX, 0.6, 1
    y = 24
    for ln in lines:
        (tw, th), _ = cv2.getTextSize(ln, font, scale, thick)
        cv2.rectangle(frame, (6, y - th - 4), (14 + tw, y + 4), (0, 0, 0), -1)
        color = (0, 0, 255) if ln == "REC" else (0, 255, 0)
        cv2.putText(frame, ln, (10, y), font, scale, color, thick, cv2.LINE_AA)
        y += th + 10


def save_snapshot(frame):
    name = "hdmi_snapshot_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".png"
    try:
        cv2.imwrite(name, frame)
        print("Снимок сохранён:", os.path.abspath(name))
    except cv2.error as e:
        print("Не удалось сохранить снимок:", e)


def start_recording(width, height, fps):
    name = "hdmi_record_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".mp4"
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(name, fourcc, fps if fps > 0 else 30.0, (width, height))
    if not writer.isOpened():
        writer.release()
        return None, name
    print("Запись началась:", os.path.abspath(name))
    return writer, name


def print_help():
    print(
        "Управление: q/Esc — выход, f — полный экран, s — снимок, "
        "r — запись, i — информация, h — помощь"
    )


def print_no_devices_help():
    """
    Понятное объяснение, почему устройств нет, и что с этим делать.
    Ключевой момент: HDMI-разъём почти всегда работает только на ВЫХОД,
    принимать сигнал через него нельзя — нужна внешняя карта захвата.
    """
    print()
    print("Видеоустройства не найдены.")
    print()
    print("Важно: разъём HDMI на ноутбуке/ПК почти всегда работает только")
    print("на ВЫХОД — через него можно вывести картинку на монитор или телевизор,")
    print("но ПРИНЯТЬ сигнал через тот же разъём невозможно (это не вход).")
    print()
    print("Чтобы принимать HDMI, нужна внешняя карта захвата, например:")
    print("  * USB HDMI-коллектор («карта захвата», USB 2.0/3.0)")
    print("  * внутренняя PCIe-карта видеозахвата")
    print("Подключение: источник (приставка/камера/второй ПК) --HDMI--> карта")
    print("захвата --> USB/PCIe --> этот компьютер.")
    print()
    print("После подключения карты:")
    print("  Linux:   ls /dev/video*   и   v4l2-ctl --list-devices")
    print("  Windows: проверьте приложение «Камера» / диспетчер устройств")
    print("  macOS:   проверьте «Системные настройки» -> «Камера»")
    print()
    print("Если карта подключена, но не находится, проверьте кабель и драйверы,")
    print("а затем запустите программу снова: python3 hdmi_viewer.py --list")
    print()


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Просмотр сигнала с HDMI-карты захвата в отдельном окне."
    )
    p.add_argument(
        "--device", "-d",
        help="Индекс устройства (0, 1, ...), путь (/dev/video0) или файл/URL",
    )
    p.add_argument(
        "--list", "-l", action="store_true",
        help="Показать список видеоустройств и выйти",
    )
    p.add_argument(
        "--backend", "-b", default="auto",
        choices=["auto", "v4l2", "dshow", "msmf", "avfoundation", "ffmpeg", "gstreamer"],
        help="Бэкенд OpenCV (по умолчанию — auto)",
    )
    p.add_argument("--width", type=int, help="Требуемая ширина кадра")
    p.add_argument("--height", type=int, help="Требуемая высота кадра")
    p.add_argument("--fps", type=float, help="Требуемая частота кадров")
    p.add_argument(
        "--mjpeg", action="store_true",
        help="Принудительно включить MJPEG (нужно для 1080p60 на многих картах)",
    )
    p.add_argument(
        "--max-index", type=int, default=20,
        help="Сколько индексов проверять при поиске устройств (по умолчанию 20)",
    )
    return p.parse_args(argv)


def choose_device_interactive(max_index):
    """Спросить у пользователя индекс устройства в терминале."""
    devices = list_devices(max_index)
    if not devices:
        print_no_devices_help()
        return None
    print("Доступные видеоустройства:")
    for d in devices:
        fps = f"{d['fps']:.1f}" if d["fps"] > 0 else "?"
        print(f"  [{d['index']}] {d['width']}x{d['height']} @ {fps} fps")
    try:
        choice = input("Выберите индекс устройства: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    if not choice:
        return None
    try:
        return int(choice)
    except ValueError:
        print("Нужно ввести число.")
        return None


def run(device, args):
    backend = get_backend(args.backend)

    cap = open_capture(
        device, backend,
        width=args.width, height=args.height,
        fps=args.fps, mjpeg=args.mjpeg,
    )
    if cap is None:
        print(f"Не удалось открыть источник: {device}")
        print("Подсказка: запустите `--list`, чтобы увидеть доступные устройства.")
        if isinstance(device, int):
            print_no_devices_help()
        return 1

    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or args.width or 1280
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or args.height or 720
    fps = float(cap.get(cv2.CAP_PROP_FPS)) or args.fps or 30.0
    print(f"Устройство открыто: {width}x{height} @ {fps:.1f} fps")
    print_help()

    window = f"HDMI Viewer — {device}"
    cv2.namedWindow(window, cv2.WINDOW_NORMAL)
    try:
        cv2.resizeWindow(window, width, height)
    except cv2.error:
        pass

    writer = None
    record_path = None
    fullscreen = False
    show_info = True
    lost = False
    ema_fps = 0.0
    last_t = time.time()

    while True:
        ret, frame = cap.read()
        now = time.time()
        dt = now - last_t
        last_t = now
        if dt > 0:
            inst = 1.0 / dt
            ema_fps = inst if ema_fps == 0 else 0.9 * ema_fps + 0.1 * inst

        if not ret or frame is None:
            if not lost:
                print("Нет сигнала — кадр не получен.")
                lost = True
            frame = make_no_signal_frame(width, height)
        else:
            lost = False

        if writer is not None:
            writer.write(frame)

        if show_info:
            draw_overlay(frame, width, height, ema_fps, writer is not None)

        try:
            cv2.imshow(window, frame)
        except cv2.error as e:
            print("Ошибка вывода изображения. Возможно, нет графической среды (дисплея).")
            print("  ", e)
            break

        # Закрытие окна крестиком.
        try:
            if cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
                break
        except cv2.error:
            break

        key = cv2.waitKey(1) & 0xFF
        if key in (ord("q"), 27):
            break
        elif key == ord("f"):
            fullscreen = not fullscreen
            cv2.setWindowProperty(
                window, cv2.WND_PROP_FULLSCREEN,
                cv2.WINDOW_FULLSCREEN if fullscreen else cv2.WINDOW_NORMAL,
            )
        elif key == ord("s"):
            save_snapshot(frame)
        elif key == ord("r"):
            if writer is None:
                writer, record_path = start_recording(width, height, fps)
                if writer is None:
                    print("Не удалось начать запись.")
            else:
                writer.release()
                writer = None
                print("Запись сохранена:", os.path.abspath(record_path))
        elif key == ord("i"):
            show_info = not show_info
        elif key == ord("h"):
            print_help()

    if writer is not None:
        writer.release()
        print("Запись сохранена:", os.path.abspath(record_path))
    cap.release()
    try:
        cv2.destroyAllWindows()
    except cv2.error:
        pass
    return 0


def main(argv=None):
    args = parse_args(argv)

    if args.list:
        devices = list_devices(args.max_index)
        if not devices:
            print_no_devices_help()
            return 1
        print("Найдены видеоустройства:")
        for d in devices:
            fps = f"{d['fps']:.1f}" if d["fps"] > 0 else "?"
            print(f"  [{d['index']}] {d['width']}x{d['height']} @ {fps} fps")
        return 0

    device = args.device
    if device is None:
        device = choose_device_interactive(args.max_index)
        if device is None:
            return 1
    else:
        try:
            device = int(device)
        except ValueError:
            pass  # путь к устройству/файлу или URL

    return run(device, args)


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    sys.exit(main())
