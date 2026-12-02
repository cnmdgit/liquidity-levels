#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
Local Encrypted Form for OKX Demo Trading API Credentials (Windows DPAPI).
- Password-masked GUI form (tkinter)
- Encrypts credentials with Windows DPAPI (CryptProtectData), bound to the current Windows user
- Saves ciphertext to: <skill_dir>\demo_creds.dpapi
- Plaintext is NEVER written to disk or printed to console.
"""

import ctypes
import ctypes.wintypes
import json
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(SCRIPT_DIR)
CREDS_FILE = os.path.join(SKILL_DIR, "demo_creds.dpapi")


class DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def dpapi_encrypt(plaintext_bytes: bytes) -> bytes:
    if sys.platform != "win32":
        raise RuntimeError("Windows DPAPI 仅支持 Windows 系统")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    in_buf = ctypes.create_string_buffer(plaintext_bytes, len(plaintext_bytes))
    in_blob = DATA_BLOB(len(plaintext_bytes), in_buf)
    out_blob = DATA_BLOB()

    if not crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "OKXDemoTradingCreds",
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    ):
        raise ctypes.WinError()

    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def dpapi_decrypt(cipher_bytes: bytes) -> bytes:
    if sys.platform != "win32":
        raise RuntimeError("Windows DPAPI 仅支持 Windows 系统")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    in_buf = ctypes.create_string_buffer(cipher_bytes, len(cipher_bytes))
    in_blob = DATA_BLOB(len(cipher_bytes), in_buf)
    out_blob = DATA_BLOB()

    if not crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    ):
        raise ctypes.WinError()

    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def save_encrypted_creds(api_key: str, secret: str, passphrase: str):
    payload = json.dumps({
        "api_key": api_key.strip(),
        "secret": secret.strip(),
        "passphrase": passphrase.strip(),
    }).encode("utf-8")
    cipher = dpapi_encrypt(payload)
    with open(CREDS_FILE, "wb") as f:
        f.write(cipher)


def load_encrypted_creds():
    if not os.path.exists(CREDS_FILE):
        return None
    with open(CREDS_FILE, "rb") as f:
        cipher = f.read()
    raw = dpapi_decrypt(cipher)
    data = json.loads(raw.decode("utf-8"))
    return data["api_key"], data["secret"], data["passphrase"]


def launch_gui():
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.title("OKX 模拟盘 API 加密配置表单 (DPAPI)")
    root.geometry("460x290")
    root.resizable(False, False)
    root.attributes("-topmost", True)

    pad = {"padx": 16, "pady": 6}

    header = tk.Label(
        root,
        text="输入 OKX 模拟盘 V5 API 凭证\n（仅绑定当前 Windows 账户 DPAPI 加密存储，不落盘明文）",
        justify="left",
        fg="#222",
        font=("Microsoft YaHei UI", 10, "bold"),
    )
    header.pack(anchor="w", padx=16, pady=(14, 8))

    form = tk.Frame(root)
    form.pack(fill="x", **pad)

    labels = ["API Key:", "Secret Key:", "Passphrase:"]
    entries = []
    for idx, text in enumerate(labels):
        tk.Label(form, text=text, width=12, anchor="e", font=("Microsoft YaHei UI", 9)).grid(
            row=idx, column=0, pady=6, padx=(0, 8)
        )
        ent = tk.Entry(form, width=38, show="•", font=("Consolas", 10))
        ent.grid(row=idx, column=1, pady=6)
        entries.append(ent)

    show_var = tk.BooleanVar(value=False)

    def toggle_show():
        ch = "" if show_var.get() else "•"
        for e in entries:
            e.config(show=ch)

    tk.Checkbutton(
        form,
        text="临时显示输入内容（核对用）",
        variable=show_var,
        command=toggle_show,
        font=("Microsoft YaHei UI", 9),
    ).grid(row=3, column=1, sticky="w", pady=(2, 4))

    def on_save():
        ak, sk, pp = [e.get().strip() for e in entries]
        if not (ak and sk and pp):
            messagebox.showwarning("信息不完整", "请完整填写 API Key、Secret Key 和 Passphrase。", parent=root)
            return
        try:
            save_encrypted_creds(ak, sk, pp)
            messagebox.showinfo(
                "加密保存成功",
                f"已通过 Windows DPAPI 加密保存至:\n{CREDS_FILE}\n\n现在可以关闭窗口并测试连接。",
                parent=root,
            )
            root.destroy()
        except Exception as exc:
            messagebox.showerror("保存失败", f"加密保存出错: {exc}", parent=root)

    btn_frame = tk.Frame(root)
    btn_frame.pack(pady=10)
    tk.Button(
        btn_frame,
        text="加密并保存",
        command=on_save,
        width=16,
        bg="#1677ff",
        fg="white",
        font=("Microsoft YaHei UI", 10, "bold"),
    ).pack(side="left", padx=8)
    tk.Button(
        btn_frame,
        text="取消",
        command=root.destroy,
        width=10,
        font=("Microsoft YaHei UI", 10),
    ).pack(side="left", padx=8)

    entries[0].focus_set()
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--self-test":
        sample = b"dpapi-okx-demo-test"
        assert dpapi_decrypt(dpapi_encrypt(sample)) == sample
        print("DPAPI self-test OK")
    else:
        launch_gui()
