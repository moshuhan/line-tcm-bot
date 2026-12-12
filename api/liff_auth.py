# -*- coding: utf-8 -*-
"""
LIFF ID Token 驗證。

LIFF 前端用 liff.getIDToken() 拿到的 idToken 是使用者自己的瀏覽器產生的，
不可直接信任其宣稱的 userId——必須送到 LINE 官方端點驗證簽章與 client_id，
成功後才能拿到可信的 userId（對應到 Messaging API webhook 的同一組 user_id）。

需設定環境變數 LIFF_CHANNEL_ID：LIFF App 綁定的 LINE Login channel 的
Channel ID（在 LINE Developers Console 的 LIFF 分頁或 LINE Login 分頁可查到，
不是 LIFF ID 本身）。
"""
import hashlib
import os
import threading
import time

import requests

LIFF_VERIFY_URL = "https://api.line.me/oauth2/v2.1/verify"

# 驗證結果快取：同一個 ID Token 在有效期限內只向 LINE 驗證一次。
# LIFF 頁面每個動作都會呼叫 API，若每次都打 LINE 驗證端點，上百人同時使用時會多出
# 數百次對外請求、每個 API 都慢一截。key 用 token 的 SHA-256，記憶體裡不存 token 本身。
_VERIFY_CACHE = {}
_VERIFY_CACHE_LOCK = threading.Lock()
_VERIFY_CACHE_MAX = 5000


def _cache_get(key):
    with _VERIFY_CACHE_LOCK:
        hit = _VERIFY_CACHE.get(key)
        if hit and hit[0] > time.time():
            return hit[1]
        if hit:
            _VERIFY_CACHE.pop(key, None)
    return None


def _cache_put(key, exp, value):
    with _VERIFY_CACHE_LOCK:
        if len(_VERIFY_CACHE) >= _VERIFY_CACHE_MAX:
            now = time.time()
            for k in [k for k, v in _VERIFY_CACHE.items() if v[0] <= now]:
                _VERIFY_CACHE.pop(k, None)
            if len(_VERIFY_CACHE) >= _VERIFY_CACHE_MAX:
                _VERIFY_CACHE.clear()
        _VERIFY_CACHE[key] = (exp, value)


def verify_liff_id_token(id_token):
    """
    驗證 LIFF ID Token。
    成功回傳 {"user_id": str, "raw": dict}；失敗（token 無效、逾期、未設定 channel）回傳 None。
    """
    channel_id = os.getenv("LIFF_CHANNEL_ID", "").strip()
    if not channel_id:
        print("[liff_auth] 驗證失敗：未設定 LIFF_CHANNEL_ID 環境變數")
        return None
    if not id_token:
        print("[liff_auth] 驗證失敗：請求沒有帶 ID Token（LIFF Scope 是否勾了 openid？）")
        return None
    cache_key = hashlib.sha256(f"{channel_id}:{id_token}".encode("utf-8")).hexdigest()
    cached = _cache_get(cache_key)
    if cached:
        return cached
    try:
        resp = requests.post(
            LIFF_VERIFY_URL,
            data={"id_token": id_token, "client_id": channel_id},
            timeout=5,
        )
        if resp.status_code != 200:
            # 只記錄 LINE 回的錯誤說明（例如 IdToken expired / Invalid IdToken audience），不記錄 token 本身
            try:
                detail = resp.json().get("error_description") or resp.text[:200]
            except Exception:
                detail = resp.text[:200]
            print(f"[liff_auth] 驗證失敗：LINE 回 {resp.status_code}，{detail}（LIFF_CHANNEL_ID={channel_id}）")
            return None
        data = resp.json()
        user_id = (data.get("sub") or "").strip()
        if not user_id:
            print("[liff_auth] 驗證失敗：LINE 回傳內容沒有 sub")
            return None
        result = {"user_id": user_id, "raw": data}
        # 用 LINE 回傳的 exp（token 到期時間）當快取期限，提早 30 秒失效；最長快取 1 小時
        try:
            exp = min(float(data.get("exp") or 0) - 30, time.time() + 3600)
        except Exception:
            exp = time.time() + 300
        if exp > time.time():
            _cache_put(cache_key, exp, result)
        return result
    except Exception as e:
        print(f"[liff_auth] 驗證失敗：呼叫 LINE 驗證端點發生例外 {e!r}")
        return None
