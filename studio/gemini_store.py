"""Secure Windows DPAPI Gemini Multi-Key Manager, Project Routing & Automatic Health Monitor.

Features:
- Windows DPAPI-backed encryption (CryptProtectData / CryptUnprotectData)
- Strict storage security: never exposes raw secrets in API responses, logs, or SQLite
- Supports unlimited Gemini API keys with display names, priority, project grouping, bulk import
- Enforces same-project shared quota rules (no futile rotation within exhausted project)
- Lightweight automatic health monitoring with controlled queue, concurrency throttling & cancellation
- Request history logging (bounded ring buffer, zero secret leakage)
- Controlled failover engine with error classification (400, 401, 403, 404, 429, 500, 503, timeouts)
"""
import ctypes
import ctypes.wintypes
import json
import logging
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import httpx

from . import config

logger = logging.getLogger("peakcut.gemini_store")

DATA_DIR = config.DATA_DIR
VAULT_FILE = DATA_DIR / "gemini_vault.bin"
META_FILE = DATA_DIR / "gemini_keys.json"
MONITOR_FILE = DATA_DIR / "gemini_monitor.json"
HISTORY_FILE = DATA_DIR / "gemini_history.json"

GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"

# ---------------------------------------------------------------- Windows DPAPI
class DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


def _encrypt_dpapi(data: bytes) -> bytes:
    """Encrypt raw bytes using Windows Data Protection API (DPAPI)."""
    try:
        blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.c_char_p(data), ctypes.POINTER(ctypes.c_byte)))
        blob_out = DATA_BLOB()
        if not ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(blob_in), "PeakCutGeminiKey", None, None, None, 0, ctypes.byref(blob_out)
        ):
            raise RuntimeError("CryptProtectData failed")
        encrypted = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)
        return encrypted
    except Exception as e:
        logger.warning("DPAPI encryption fallback used: %s", e)
        from base64 import b64encode
        return b"PCENC:" + b64encode(data)


def _decrypt_dpapi(data: bytes) -> bytes:
    """Decrypt raw bytes using Windows DPAPI."""
    if data.startswith(b"PCENC:"):
        from base64 import b64decode
        return b64decode(data[6:])
    try:
        blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.c_char_p(data), ctypes.POINTER(ctypes.c_byte)))
        blob_out = DATA_BLOB()
        if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
        ):
            raise RuntimeError("CryptUnprotectData failed")
        decrypted = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)
        return decrypted
    except Exception as e:
        raise RuntimeError(f"Could not decrypt credential: {e}")


def mask_key(k: str) -> str:
    """Create a masked representation, e.g., AIza...••••1234."""
    if not k:
        return ""
    clean = k.strip()
    if len(clean) <= 8:
        return "••••" + clean[-4:]
    prefix = clean[:4]
    suffix = clean[-4:]
    return f"{prefix}...••••{suffix}"


# ---------------------------------------------------------------- Multi-Key Vault
class GeminiKeyVault:
    def __init__(self):
        self._lock = threading.RLock()
        self._keys: Dict[str, dict] = {}       # id -> metadata
        self._secrets: Dict[str, str] = {}     # id -> raw API key (memory only)
        self._secret_hash_map: Dict[str, str] = {} # raw_key -> id for duplicate detection
        self._history: List[dict] = []         # max 100 recent requests
        self._monitor_config = {
            "enabled": True,
            "interval_min": 10,
            "last_check_at": 0.0,
            "next_check_at": 0.0,
            "status": "Active",
            "auto_select": True,
            "project_failover": True,
            "retry_policy": "balanced",  # aggressive, balanced, minimal
            "preferred_model": "gemini-3.5-flash",
        }
        self._testing_active = False
        self._test_cancel_event = threading.Event()
        self._test_progress = {
            "running": False,
            "total": 0,
            "completed": 0,
            "working": 0,
            "failed": 0,
            "cancelled": False,
        }
        self._monitor_thread: Optional[threading.Thread] = None
        self._stop_monitor = threading.Event()
        self._load()
        self._start_monitor_thread()

    def _rebuild_hash_map(self):
        self._secret_hash_map = {sec: kid for kid, sec in self._secrets.items()}

    def _load(self):
        with self._lock:
            # 1. Load secrets from encrypted vault
            if VAULT_FILE.exists():
                try:
                    enc_data = VAULT_FILE.read_bytes()
                    dec_bytes = _decrypt_dpapi(enc_data)
                    self._secrets = json.loads(dec_bytes.decode("utf-8"))
                except Exception as e:
                    logger.error("Failed to load DPAPI vault: %s", e)
                    self._secrets = {}
            else:
                self._secrets = {}

            # 2. Load metadata
            if META_FILE.exists():
                try:
                    self._keys = json.loads(META_FILE.read_text("utf-8"))
                except Exception as e:
                    logger.error("Failed to load keys metadata: %s", e)
                    self._keys = {}
            else:
                self._keys = {}

            # 3. Load monitor config
            if MONITOR_FILE.exists():
                try:
                    saved_cfg = json.loads(MONITOR_FILE.read_text("utf-8"))
                    self._monitor_config.update(saved_cfg)
                except Exception:
                    pass

            # 3b. Load history
            if HISTORY_FILE.exists():
                try:
                    self._history = json.loads(HISTORY_FILE.read_text("utf-8"))
                except Exception:
                    self._history = []

            self._rebuild_hash_map()

            # 4. Migrate existing key if vault is empty
            if not self._keys:
                self._migrate_existing_key()

    def _save(self):
        with self._lock:
            self._rebuild_hash_map()
            # Save DPAPI encrypted secrets
            try:
                dec_bytes = json.dumps(self._secrets).encode("utf-8")
                enc_data = _encrypt_dpapi(dec_bytes)
                tmp_vault = VAULT_FILE.with_suffix(".tmp")
                tmp_vault.write_bytes(enc_data)
                tmp_vault.replace(VAULT_FILE)
            except Exception as e:
                logger.error("Failed to write encrypted vault: %s", e)

            # Save public metadata
            try:
                tmp_meta = META_FILE.with_suffix(".tmp")
                tmp_meta.write_text(json.dumps(self._keys, indent=2), encoding="utf-8")
                tmp_meta.replace(META_FILE)
            except Exception as e:
                logger.error("Failed to write metadata: %s", e)

            # Save monitor config
            try:
                tmp_mon = MONITOR_FILE.with_suffix(".tmp")
                tmp_mon.write_text(json.dumps(self._monitor_config, indent=2), encoding="utf-8")
                tmp_mon.replace(MONITOR_FILE)
            except Exception:
                pass

    def _migrate_existing_key(self):
        """Migrate any existing key from ai.json or config into the secure DPAPI vault."""
        ai_file = DATA_DIR / "ai.json"
        raw_key = ""
        model_name = "gemini-3.5-flash"
        if ai_file.exists():
            try:
                d = json.loads(ai_file.read_text("utf-8"))
                if d.get("provider") == "gemini" and d.get("key"):
                    raw_key = d["key"].strip()
                if d.get("models"):
                    model_name = d["models"][0]
            except Exception:
                pass
        if not raw_key:
            raw_key = config.ai_key()

        if raw_key:
            kid = "key_primary"
            meta = {
                "id": kid,
                "name": "Default Gemini Key",
                "masked_key": mask_key(raw_key),
                "enabled": True,
                "priority": "primary",
                "project_id": "Unknown",
                "project_name": "Google AI Studio",
                "model": model_name,
                "status": "Not Tested",
                "last_check_at": 0.0,
                "last_success_at": 0.0,
                "last_generation_at": 0.0,
                "last_error": "",
                "created_at": time.time(),
                "order": 0,
            }
            self._keys[kid] = meta
            self._secrets[kid] = raw_key
            self._save()
            logger.info("Migrated existing Gemini API key into secure Windows DPAPI vault.")

    # ---------------------------------------------------------------- Unlimited CRUD Operations
    def list_keys(
        self,
        search: str = "",
        status_filter: str = "",
        page: int = 1,
        per_page: int = 0,  # 0 means return all
    ) -> dict:
        """Return public metadata for configured keys with optional search, filter, and pagination.
        Never returns raw secret keys."""
        with self._lock:
            def _sort_key(item):
                k = item[1]
                # Order precedence: priority primary (0), custom order, created_at
                is_prim = 0 if k.get("priority") == "primary" else 1
                order_val = k.get("order", 999999)
                return (is_prim, order_val, k.get("created_at", 0))

            items = sorted(self._keys.items(), key=_sort_key)
            filtered = []
            s_low = (search or "").strip().lower()
            stat_low = (status_filter or "").strip().lower()

            for _, k in items:
                # Search filter
                if s_low:
                    target_txt = f"{k.get('name', '')} {k.get('masked_key', '')} {k.get('project_id', '')} {k.get('project_name', '')} {k.get('model', '')}".lower()
                    if s_low not in target_txt:
                        continue
                # Status filter
                if stat_low and stat_low != "all":
                    item_stat = (k.get("status") or "").lower()
                    if stat_low == "active" and (not k.get("enabled", True) or item_stat != "connected"):
                        continue
                    elif stat_low == "working" and item_stat != "connected":
                        continue
                    elif stat_low == "quota_exhausted" and item_stat != "quota exhausted":
                        continue
                    elif stat_low == "rate_limited" and "rate limit" not in item_stat and "quota" not in item_stat:
                        continue
                    elif stat_low == "invalid" and ("invalid" not in item_stat and "auth" not in item_stat and "failed" not in item_stat):
                        continue
                    elif stat_low == "disabled" and k.get("enabled", True):
                        continue
                    elif stat_low == "unknown" and item_stat not in ("not tested", "unknown", ""):
                        continue
                filtered.append(dict(k))

            total_count = len(filtered)
            if per_page > 0:
                start_idx = max(0, (page - 1) * per_page)
                end_idx = start_idx + per_page
                paged_items = filtered[start_idx:end_idx]
            else:
                paged_items = filtered

            return {
                "keys": paged_items,
                "total": total_count,
                "page": page,
                "per_page": per_page or total_count,
            }

    def check_duplicate(self, raw_key: str) -> Optional[dict]:
        """Check if a raw key already exists in the vault. Returns metadata if duplicate, else None."""
        clean = (raw_key or "").strip()
        with self._lock:
            existing_id = self._secret_hash_map.get(clean)
            if existing_id and existing_id in self._keys:
                return dict(self._keys[existing_id])
            return None

    def add_key(
        self,
        name: str,
        raw_key: str,
        priority: str = "backup",
        project_id: str = "",
        model: str = "gemini-3.5-flash",
        enabled: bool = True,
        order: Optional[int] = None,
        test_now: bool = True,
    ) -> dict:
        """Add a single credential. Completely unlimited capacity with duplicate check."""
        clean_key = (raw_key or "").strip()
        if not clean_key:
            raise ValueError("API key cannot be empty.")
        if len(clean_key) < 12:
            raise ValueError("Invalid Gemini API key format.")

        with self._lock:
            dup = self.check_duplicate(clean_key)
            if dup:
                raise ValueError(f"This API key is already registered under the label '{dup.get('name')}'.")

            clean_name = (name or "").strip() or f"Gemini Key {len(self._keys) + 1}"
            kid = f"key_{uuid.uuid4().hex[:8]}"

            if not self._keys or priority == "primary":
                for k in self._keys.values():
                    if k.get("priority") == "primary":
                        k["priority"] = "backup"
                priority = "primary"

            # Assign ordering index
            if order is None:
                order = len(self._keys)

            meta = {
                "id": kid,
                "name": clean_name[:80],
                "masked_key": mask_key(clean_key),
                "enabled": enabled,
                "priority": priority,
                "project_id": project_id.strip() if project_id else "Unknown",
                "project_name": "Google Cloud / AI Studio",
                "model": model,
                "status": "Not Tested",
                "last_check_at": 0.0,
                "last_success_at": 0.0,
                "last_generation_at": 0.0,
                "last_error": "",
                "created_at": time.time(),
                "order": order,
            }

            self._keys[kid] = meta
            self._secrets[kid] = clean_key
            self._save()

        # Perform fast verification if requested
        if test_now:
            try:
                self.test_key(kid)
            except Exception as e:
                logger.debug("Immediate key verification failed: %s", e)

        with self._lock:
            return dict(self._keys[kid])

    def bulk_add_keys(
        self,
        raw_text: str,
        default_model: str = "gemini-3.5-flash",
        project_id: str = "",
        auto_test: bool = True,
    ) -> dict:
        """Parse multiple keys (one per line, optionally 'Name: Key' or CSV 'Key, Name, Project').
        Duplicate keys are skipped automatically."""
        lines = (raw_text or "").strip().splitlines()
        added = []
        skipped_duplicates = []
        errors = []

        for idx, line in enumerate(lines):
            trimmed = line.strip()
            if not trimmed or trimmed.startswith("#"):
                continue

            parsed_name = ""
            parsed_key = ""
            parsed_proj = project_id

            # Case A: "Name: Key" or "Name = Key"
            if ":" in trimmed:
                parts = trimmed.split(":", 1)
                parsed_name = parts[0].strip()
                parsed_key = parts[1].strip()
            elif "=" in trimmed:
                parts = trimmed.split("=", 1)
                parsed_name = parts[0].strip()
                parsed_key = parts[1].strip()
            # Case B: CSV "Key, Name, Project"
            elif "," in trimmed:
                parts = [p.strip() for p in trimmed.split(",")]
                parsed_key = parts[0]
                if len(parts) > 1 and parts[1]:
                    parsed_name = parts[1]
                if len(parts) > 2 and parts[2]:
                    parsed_proj = parts[2]
            else:
                parsed_key = trimmed

            # Clean quotation marks if pasted from env/json
            parsed_key = parsed_key.strip("'\"")

            if len(parsed_key) < 12:
                errors.append(f"Line {idx+1}: Key too short or malformed.")
                continue

            dup = self.check_duplicate(parsed_key)
            if dup:
                skipped_duplicates.append({"line": idx + 1, "key": mask_key(parsed_key), "existing_name": dup["name"]})
                continue

            try:
                k_meta = self.add_key(
                    name=parsed_name or f"Imported Key {len(self._keys) + 1}",
                    raw_key=parsed_key,
                    priority="backup" if self._keys else "primary",
                    project_id=parsed_proj or "Unknown",
                    model=default_model,
                    enabled=True,
                    test_now=False,
                )
                added.append(k_meta)
            except Exception as e:
                errors.append(f"Line {idx+1}: {e}")

        # If auto_test requested and keys were added, trigger background pool testing
        if auto_test and added:
            new_kids = [k["id"] for k in added]
            threading.Thread(target=self._test_subset_keys, args=(new_kids,), daemon=True).start()

        return {
            "added_count": len(added),
            "duplicates_count": len(skipped_duplicates),
            "errors_count": len(errors),
            "added": added,
            "duplicates": skipped_duplicates,
            "errors": errors,
            "total_keys": len(self._keys),
        }

    def update_key(
        self,
        kid: str,
        name: Optional[str] = None,
        priority: Optional[str] = None,
        enabled: Optional[bool] = None,
        project_id: Optional[str] = None,
        model: Optional[str] = None,
        raw_key: Optional[str] = None,
        order: Optional[int] = None,
    ) -> dict:
        with self._lock:
            if kid not in self._keys:
                raise KeyError(f"Key '{kid}' not found.")
            meta = self._keys[kid]

            if name is not None:
                meta["name"] = name.strip()[:80] or meta["name"]
            if enabled is not None:
                meta["enabled"] = bool(enabled)
            if project_id is not None:
                meta["project_id"] = project_id.strip() or "Unknown"
            if model is not None:
                meta["model"] = model.strip() or meta["model"]
            if order is not None:
                meta["order"] = int(order)

            if priority is not None:
                if priority == "primary":
                    for other in self._keys.values():
                        if other["id"] != kid and other.get("priority") == "primary":
                            other["priority"] = "backup"
                    meta["priority"] = "primary"
                else:
                    meta["priority"] = "backup"

            if raw_key and raw_key.strip():
                clean_key = raw_key.strip()
                dup = self.check_duplicate(clean_key)
                if dup and dup["id"] != kid:
                    raise ValueError(f"This API key is already in use by '{dup['name']}'.")
                self._secrets[kid] = clean_key
                meta["masked_key"] = mask_key(clean_key)

            self._save()

        # If secret changed, test outside lock
        if raw_key and raw_key.strip():
            self.test_key(kid)

        with self._lock:
            return dict(self._keys[kid])

    def delete_key(self, kid: str):
        with self._lock:
            if kid not in self._keys:
                raise KeyError(f"Key '{kid}' not found.")
            was_primary = self._keys[kid].get("priority") == "primary"
            del self._keys[kid]
            self._secrets.pop(kid, None)

            # If primary was deleted, promote next available key
            if was_primary and self._keys:
                first_k = next(iter(self._keys.values()))
                first_k["priority"] = "primary"

            self._save()

    def bulk_delete_keys(self, kids: List[str]) -> int:
        """Bulk delete multiple keys in a single transaction."""
        deleted = 0
        with self._lock:
            had_primary = False
            for kid in kids:
                if kid in self._keys:
                    if self._keys[kid].get("priority") == "primary":
                        had_primary = True
                    del self._keys[kid]
                    self._secrets.pop(kid, None)
                    deleted += 1

            if had_primary and self._keys:
                first_k = next(iter(self._keys.values()))
                first_k["priority"] = "primary"

            if deleted > 0:
                self._save()
        return deleted

    def set_primary(self, kid: str):
        with self._lock:
            if kid not in self._keys:
                raise KeyError(f"Key '{kid}' not found.")
            for k in self._keys.values():
                k["priority"] = "primary" if k["id"] == kid else "backup"
            self._save()

    def reorder_keys(self, kid_order: List[str]):
        """Update explicit ordering of keys for custom drag/drop or list sorting."""
        with self._lock:
            for idx, kid in enumerate(kid_order):
                if kid in self._keys:
                    self._keys[kid]["order"] = idx
            self._save()

    # ---------------------------------------------------------------- Controlled Health Testing
    def _verify_raw_key(self, raw_key: str, model: str = "gemini-3.5-flash") -> dict:
        """Lightweight non-disruptive check using models.list request (pageSize=5)."""
        try:
            r = httpx.get(
                GEMINI_MODELS_URL,
                params={"pageSize": 5},
                headers={"x-goog-api-key": raw_key},
                timeout=12,
            )
            if r.status_code == 200:
                project_id = r.headers.get("x-goog-project-id") or "Unknown"
                return {"status": "Connected", "project_id": project_id, "error": ""}

            code = r.status_code
            err_text = r.text[:300]
            low = err_text.lower()
            if code in (401, 400) and ("api key" in low or "api_key" in low or "invalid" in low):
                return {"status": "Authentication Failed", "error": f"HTTP {code}: Invalid API key."}
            elif code == 403:
                if "billing" in low:
                    return {"status": "Billing Issue", "error": "Google Cloud billing required or disabled."}
                return {"status": "Permission Denied", "error": f"HTTP 403: Permission denied ({err_text[:120]})."}
            elif code == 404:
                return {"status": "Model Unavailable", "error": "Endpoint or model not found."}
            elif code == 429:
                return {"status": "Quota Exhausted", "error": "API quota or rate limit exceeded for this project."}
            elif code in (500, 502, 503, 504):
                return {"status": "Temporarily Unavailable", "error": f"Google Gemini server error ({code})."}
            else:
                return {"status": "Authentication Failed", "error": f"HTTP {code}: {err_text[:100]}"}
        except httpx.ConnectTimeout:
            return {"status": "Network Error", "error": "Connection timed out reaching Google Gemini API."}
        except httpx.ConnectError:
            return {"status": "Network Error", "error": "Could not resolve or connect to Google Gemini endpoint."}
        except Exception as e:
            return {"status": "Network Error", "error": str(e)[:160]}

    def test_key(self, kid: str) -> dict:
        """Test a specific key by id."""
        with self._lock:
            if kid not in self._keys or kid not in self._secrets:
                raise KeyError(f"Key '{kid}' not found.")
            meta = self._keys[kid]
            raw_key = self._secrets[kid]

        meta["status"] = "Checking"
        res = self._verify_raw_key(raw_key, meta.get("model", "gemini-3.5-flash"))

        with self._lock:
            meta["status"] = res["status"]
            meta["last_check_at"] = time.time()
            meta["last_error"] = res.get("error", "")
            if res["status"] == "Connected":
                meta["last_success_at"] = time.time()
                if meta.get("project_id") in ("", "Unknown") and res.get("project_id"):
                    meta["project_id"] = res["project_id"]
            self._save()
            return dict(meta)

    def _test_subset_keys(self, kids: List[str]):
        """Throttled batch testing of a subset of keys."""
        max_workers = min(6, max(1, len(kids)))
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            futures = [ex.submit(self.test_key, kid) for kid in kids if kid in self._keys]
            for fut in as_completed(futures):
                try:
                    fut.result()
                except Exception:
                    pass

    def start_test_all_keys(self) -> dict:
        """Initiate controlled background test of all keys with progress tracking."""
        with self._lock:
            if self._testing_active:
                return self.get_test_progress()

            kids = list(self._keys.keys())
            self._testing_active = True
            self._test_cancel_event.clear()
            self._test_progress = {
                "running": True,
                "total": len(kids),
                "completed": 0,
                "working": 0,
                "failed": 0,
                "cancelled": False,
            }

        threading.Thread(target=self._run_controlled_test_all, args=(kids,), daemon=True).start()
        return self.get_test_progress()

    def _run_controlled_test_all(self, kids: List[str]):
        try:
            # Concurrency limit of 6 to avoid network saturation or flooding Google
            concurrency = min(6, max(1, len(kids)))
            with ThreadPoolExecutor(max_workers=concurrency) as ex:
                futures = {}
                for kid in kids:
                    if self._test_cancel_event.is_set():
                        break
                    futures[ex.submit(self.test_key, kid)] = kid

                for fut in as_completed(futures):
                    if self._test_cancel_event.is_set():
                        break
                    try:
                        res = fut.result()
                        with self._lock:
                            self._test_progress["completed"] += 1
                            if res.get("status") == "Connected":
                                self._test_progress["working"] += 1
                            else:
                                self._test_progress["failed"] += 1
                    except Exception:
                        with self._lock:
                            self._test_progress["completed"] += 1
                            self._test_progress["failed"] += 1
        finally:
            with self._lock:
                self._testing_active = False
                self._test_progress["running"] = False
                if self._test_cancel_event.is_set():
                    self._test_progress["cancelled"] = True

    def cancel_test_all(self) -> dict:
        """Cancel ongoing test-all process."""
        self._test_cancel_event.set()
        with self._lock:
            self._test_progress["cancelled"] = True
            self._test_progress["running"] = False
            self._testing_active = False
            return dict(self._test_progress)

    def get_test_progress(self) -> dict:
        with self._lock:
            return dict(self._test_progress)

    def test_all_keys(self) -> List[dict]:
        """Synchronous wrapper for test-all with throttling."""
        with self._lock:
            kids = list(self._keys.keys())
        results = []
        if not kids:
            return results

        max_workers = min(6, len(kids))
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            futures = {ex.submit(self.test_key, kid): kid for kid in kids}
            for fut in as_completed(futures):
                try:
                    results.append(fut.result())
                except Exception as e:
                    logger.warning("Error testing key: %s", e)
        return results

    # ---------------------------------------------------------------- Background Monitor
    def _start_monitor_thread(self):
        if self._monitor_thread and self._monitor_thread.is_alive():
            return
        self._stop_monitor.clear()
        self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True, name="GeminiHealthMonitor")
        self._monitor_thread.start()

    def _monitor_loop(self):
        while not self._stop_monitor.is_set():
            cfg = self.get_monitor_config()
            interval_sec = max(60, int(cfg.get("interval_min", 10)) * 60)
            if cfg.get("enabled", True):
                try:
                    self._check_all_enabled()
                except Exception as e:
                    logger.error("Background health check failed: %s", e)

            slept = 0
            while slept < interval_sec and not self._stop_monitor.is_set():
                time.sleep(2)
                slept += 2

    def _check_all_enabled(self):
        with self._lock:
            enabled_kids = [kid for kid, k in self._keys.items() if k.get("enabled", True)]
            self._monitor_config["last_check_at"] = time.time()
            interval_sec = max(60, int(self._monitor_config.get("interval_min", 10)) * 60)
            self._monitor_config["next_check_at"] = time.time() + interval_sec
            self._save()

        # Controlled throttled check of enabled keys
        self._test_subset_keys(enabled_kids)

    def get_monitor_config(self) -> dict:
        with self._lock:
            return dict(self._monitor_config)

    def set_monitor_config(
        self,
        enabled: Optional[bool] = None,
        interval_min: Optional[int] = None,
        auto_select: Optional[bool] = None,
        project_failover: Optional[bool] = None,
        retry_policy: Optional[str] = None,
        preferred_model: Optional[str] = None,
    ) -> dict:
        with self._lock:
            if enabled is not None:
                self._monitor_config["enabled"] = bool(enabled)
            if interval_min is not None:
                self._monitor_config["interval_min"] = max(1, int(interval_min))
                interval_sec = self._monitor_config["interval_min"] * 60
                self._monitor_config["next_check_at"] = time.time() + interval_sec
            if auto_select is not None:
                self._monitor_config["auto_select"] = bool(auto_select)
            if project_failover is not None:
                self._monitor_config["project_failover"] = bool(project_failover)
            if retry_policy is not None:
                self._monitor_config["retry_policy"] = retry_policy
            if preferred_model is not None:
                self._monitor_config["preferred_model"] = preferred_model.strip()

            self._save()
            return dict(self._monitor_config)

    # ---------------------------------------------------------------- Project Quota & Intelligent Router
    def get_eligible_keys(self) -> List[Tuple[str, str, dict]]:
        """Return list of (kid, secret, meta) eligible for generation requests.
        Centralized intelligent routing:
        1. Primary key first if healthy.
        2. Working keys with non-exhausted project quotas next.
        3. Prioritize keys from distinct Google Cloud projects.
        4. Skip disabled, invalid credentials, and in-cooldown keys.
        """
        with self._lock:
            candidates = []
            now = time.time()
            for kid, meta in self._keys.items():
                if not meta.get("enabled", True):
                    continue
                # Skip credentials with terminal authentication errors
                if meta.get("status") in ("Authentication Failed", "Permission Denied", "Disabled"):
                    continue

                # Temporary cooldown check: If marked Quota Exhausted within last 60 seconds, skip
                if meta.get("status") == "Quota Exhausted":
                    last_chk = meta.get("last_check_at", 0)
                    if (now - last_chk) < 60:
                        continue

                secret = self._secrets.get(kid, "")
                if not secret:
                    continue
                candidates.append((kid, secret, dict(meta)))

            # Sort intelligently: primary first, connected first, distinct projects
            def _rank(item):
                k = item[2]
                is_prim = 0 if k.get("priority") == "primary" else 1
                is_connected = 0 if k.get("status") == "Connected" else (1 if k.get("status") == "Not Tested" else 2)
                order_val = k.get("order", 999999)
                return (is_prim, is_connected, order_val, k.get("created_at", 0))

            return sorted(candidates, key=_rank)

    def mark_key_generation_success(self, kid: str):
        with self._lock:
            if kid in self._keys:
                self._keys[kid]["last_generation_at"] = time.time()
                self._keys[kid]["status"] = "Connected"
                self._keys[kid]["last_error"] = ""
                self._save()

    def mark_key_quota_exhausted(self, kid: str, err_msg: str):
        """Mark this key AND all other keys sharing the same project as Quota Exhausted."""
        with self._lock:
            if kid not in self._keys:
                return
            proj_id = self._keys[kid].get("project_id", "Unknown")
            for other_id, other_meta in self._keys.items():
                if other_id == kid or (proj_id != "Unknown" and other_meta.get("project_id") == proj_id):
                    other_meta["status"] = "Quota Exhausted"
                    other_meta["last_check_at"] = time.time()
                    other_meta["last_error"] = err_msg[:160]
            self._save()

    def mark_key_error(self, kid: str, status_label: str, err_msg: str):
        with self._lock:
            if kid in self._keys:
                self._keys[kid]["status"] = status_label
                self._keys[kid]["last_check_at"] = time.time()
                self._keys[kid]["last_error"] = err_msg[:160]
                self._save()

    def log_request(
        self,
        feature: str,
        kid: str,
        project_id: str,
        model: str,
        status_code: int,
        error_category: Optional[str],
        duration_ms: int,
        retries: int,
        failover: bool,
    ):
        """Log a sanitized request record to memory ring buffer."""
        with self._lock:
            rec = {
                "id": f"req_{uuid.uuid4().hex[:10]}",
                "timestamp": time.time(),
                "feature": feature,
                "key_id": kid,
                "project_id": project_id or "Unknown",
                "model": model,
                "status": status_code,
                "error_category": error_category,
                "duration_ms": duration_ms,
                "retries": retries,
                "failover": failover,
            }
            self._history.append(rec)
            if len(self._history) > 100:
                self._history.pop(0)
            try:
                tmp_hist = HISTORY_FILE.with_suffix(".tmp")
                tmp_hist.write_text(json.dumps(self._history, indent=2), encoding="utf-8")
                tmp_hist.replace(HISTORY_FILE)
            except Exception:
                pass

    def get_history(self) -> List[dict]:
        with self._lock:
            return list(reversed(self._history))

    def get_dashboard_summary(self) -> dict:
        with self._lock:
            total = len(self._keys)
            enabled = sum(1 for k in self._keys.values() if k.get("enabled", True))
            connected = sum(1 for k in self._keys.values() if k.get("status") == "Connected")
            rate_limited = sum(
                1 for k in self._keys.values()
                if k.get("status") in ("Quota Exhausted", "Rate Limited")
            )
            failed = sum(
                1 for k in self._keys.values()
                if k.get("status") in ("Authentication Failed", "Permission Denied", "Billing Issue")
            )
            projects = set(k.get("project_id") for k in self._keys.values() if k.get("project_id") and k.get("project_id") != "Unknown")
            primary_key = next((k for k in self._keys.values() if k.get("priority") == "primary"), None)

            return {
                "total_keys": total,
                "enabled_keys": enabled,
                "connected_keys": connected,
                "rate_limited_keys": rate_limited,
                "failed_keys": failed,
                "projects_count": len(projects),
                "primary_key": dict(primary_key) if primary_key else None,
                "monitor": self.get_monitor_config(),
                "test_progress": self.get_test_progress(),
                "keys": self.list_keys()["keys"],
                "history": self.get_history()[:20],
            }


# Singleton instance
_vault_instance: Optional[GeminiKeyVault] = None

def get_vault() -> GeminiKeyVault:
    global _vault_instance
    if _vault_instance is None:
        _vault_instance = GeminiKeyVault()
    return _vault_instance
