from __future__ import annotations
import base64
import ctypes
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import uuid
from copy import deepcopy
from datetime import datetime, timezone, timedelta
from pathlib import Path
from .rules import defaults
from .engine import duplicate_checks, validate_rule, MAX_RULES
from .redaction import replacement

KST = timezone(timedelta(hours=9))

def now():
    return datetime.now(KST).isoformat(timespec="seconds")

def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with temp.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)

def protect(data: bytes, decrypt=False):
    if os.name != "nt":
        raise RuntimeError("이 프로그램은 Windows에서 실행해야 합니다.")
    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", ctypes.c_ulong), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]
    raw = ctypes.create_string_buffer(data)
    source = BLOB(len(data), ctypes.cast(raw, ctypes.POINTER(ctypes.c_ubyte)))
    dest = BLOB()
    api = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not api(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(dest)):
        raise OSError("Windows 보호 저장소를 열 수 없습니다. 동일 Windows 사용자로 실행하세요.")
    try:
        return ctypes.string_at(dest.pbData, dest.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(dest.pbData)

class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.admin_sessions = {}
        self.config_path = self.root / "settings.json"
        self.rules_path = self.root / "criteria.protected.json"
        if self.config_path.exists():
            self.config = json.loads(self.config_path.read_text("utf-8"))
        else:
            self.config = {"schema": 1, "auto_update": False, "update_source": "", "check_times": ["09:00", "14:00"],
                           "admin": None, "login_failures": 0, "locked_until": 0, "last_update_check": "", "ack_version": ""}
            atomic_json(self.config_path, self.config)
        if self.rules_path.exists():
            envelope = json.loads(self.rules_path.read_text("utf-8"))
            self.rules = json.loads(protect(base64.b64decode(envelope["data"]), True))
            incoming = {r["id"]: r for r in defaults()}
            merged = []
            for existing in self.rules:
                if existing.get("builtin") and existing["id"] in incoming:
                    current = incoming.pop(existing["id"])
                    current["enabled"] = existing["enabled"]
                    merged.append(current)
                else:
                    existing = {**existing, "replacement": replacement(existing.get("replacement", ""))}
                    merged.append(existing)
            merged.extend(incoming.values())
            if merged != self.rules:
                self.rules = merged
                self._save_rules()
                self.audit("기준 패키지·치환 표시 동기화", count=len(merged), status="기본 기준 보완 반영 · 기존 ON/OFF·관리자 기준 유지")
        else:
            self.rules = defaults()
            self._save_rules()
        for rule in self.rules:
            validate_rule(rule)

    def _save_rules(self):
        payload = json.dumps(self.rules, ensure_ascii=False).encode()
        atomic_json(self.rules_path, {"schema": 1, "protection": "Windows DPAPI current user", "data": base64.b64encode(protect(payload)).decode()})

    def snapshot(self):
        with self.lock:
            return deepcopy(self.rules)

    @staticmethod
    def _document_settings(value):
        extensions=value.get("extensions", [".csv",".docx",".txt",".xlsx"])
        if not isinstance(extensions,list) or not extensions or any(x not in {".csv",".docx",".txt",".xlsx"} for x in extensions):
            raise ValueError("검사할 문서 형식을 하나 이상 선택하세요.")
        result={"extensions":sorted(set(extensions))}
        for name in ("source","output"):
            path=value.get(name,"")
            if not isinstance(path,str) or "\x00" in path or len(path)>32767 or (path and not Path(path).is_absolute()):
                raise ValueError("폴더는 드라이브를 포함한 전체 경로로 지정하세요.")
            result[name]=path
        for name in ("recursive","first_row_header"):
            flag=value.get(name,True)
            if not isinstance(flag,bool):raise ValueError("폴더 검사 옵션이 올바르지 않습니다.")
            result[name]=flag
        return result

    def document_settings(self):
        path=self.root/"document-settings.protected.json"
        with self.lock:
            if not path.exists():return self._document_settings({})
            envelope=json.loads(path.read_text("utf-8"))
            value=json.loads(protect(base64.b64decode(envelope["data"]),True))
            return self._document_settings(value)

    def save_document_settings(self,value):
        settings=self._document_settings(value)
        with self.lock:
            encrypted=base64.b64encode(protect(json.dumps(settings,ensure_ascii=False).encode())).decode()
            atomic_json(self.root/"document-settings.protected.json",{"schema":1,"protection":"Windows DPAPI current user","data":encrypted})
        return settings

    def audit(self, action, **metadata):
        # Do not pass transcripts, matches, raw file names, credentials or examples.
        allowed = {"count", "findings", "rules_version", "rule_id", "version", "status", "reason", "enabled", "source_kind"}
        record = {"at": now(), "action": action, **{k: v for k, v in metadata.items() if k in allowed}}
        with self.lock, (self.root / "history.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def history(self):
        path = self.root / "history.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]

    def create_admin(self, password):
        with self.lock:
            if self.config.get("admin"):
                raise ValueError("관리자가 이미 설정되어 있습니다.")
            if len(password) < 10 or len(password) > 200:
                raise ValueError("관리자 비밀번호는 10~200자로 설정하세요.")
            salt = secrets.token_bytes(32)
            key = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)
            self.config["admin"] = {"salt": salt.hex(), "hash": key.hex(), "iterations": 600_000}
            atomic_json(self.config_path, self.config)
            self.audit("관리자 초기 설정")
            return self.login(password)

    def login(self, password):
        with self.lock:
            if time.time() < self.config.get("locked_until", 0):
                raise ValueError("비밀번호 확인 실패가 누적되었습니다. 5분 후 다시 시도하세요.")
            account = self.config.get("admin")
            if not account:
                raise ValueError("먼저 관리자 비밀번호를 설정하세요.")
            candidate = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(account["salt"]), account["iterations"]).hex()
            if not hmac.compare_digest(candidate, account["hash"]):
                self.config["login_failures"] = self.config.get("login_failures", 0) + 1
                if self.config["login_failures"] >= 5:
                    self.config["locked_until"] = time.time() + 300
                    self.config["login_failures"] = 0
                atomic_json(self.config_path, self.config)
                self.audit("관리자 인증 실패")
                raise ValueError("비밀번호가 일치하지 않습니다.")
            self.config["login_failures"] = 0
            self.config["locked_until"] = 0
            atomic_json(self.config_path, self.config)
            token = secrets.token_urlsafe(32)
            self.admin_sessions[token] = time.monotonic()
            self.audit("관리자 로그인")
            return token

    def require_admin(self, token):
        seen = self.admin_sessions.get(token, 0)
        if not seen or time.monotonic() - seen > 600:
            self.admin_sessions.pop(token, None)
            raise PermissionError("관리자 인증이 필요합니다. 변경 작업 없이 10분이 지나면 다시 인증합니다.")
        self.admin_sessions[token] = time.monotonic()

    def logout(self, token):
        self.admin_sessions.pop(token, None)

    def save_rule(self, token, candidate, reason, acknowledge_overlap=False):
        with self.lock:
            self.require_admin(token)
            if not reason.strip():
                raise ValueError("변경 사유를 입력하세요.")
            old = next((r for r in self.rules if r["id"] == candidate.get("id")), None)
            if old and old["builtin"]:
                raise ValueError("기본 기준의 원문은 보존합니다. 새 관리자 기준을 추가하세요.")
            candidate = deepcopy(candidate)
            candidate["builtin"] = False
            candidate["source"] = "admin"
            candidate["priority"] = 120
            candidate["review"] = True
            candidate["id"] = old["id"] if old else "custom-" + uuid.uuid4().hex[:12]
            issues = duplicate_checks(candidate, self.rules, candidate["id"])
            if issues:
                details="; ".join(f"{issue['name']} ({issue['reason']})" for issue in issues[:5])
                raise ValueError("중복되거나 겹치는 기준이 있어 저장하지 않았습니다: " + details)
            if not old and len(self.rules) >= MAX_RULES:
                raise ValueError("검사 기준은 최대 300개입니다.")
            new_rules = [candidate if r["id"] == candidate["id"] else r for r in self.rules]
            if not old:
                new_rules.append(candidate)
            previous = self.rules
            self.rules = new_rules
            try:
                self._save_rules()
            except Exception:
                self.rules = previous
                raise
            self.audit("관리자 기준 저장", rule_id=candidate["id"], reason="관리자 변경 사유 등록")
            # Reasons can contain personal information; keep them with the protected master.
            self._protected_revision(candidate["id"], reason)
            return candidate["id"]

    def _protected_revision(self, ident, reason):
        self.root.joinpath("master-history").mkdir(exist_ok=True)
        payload = {"at": now(), "rule_id": ident, "reason": reason, "rules": self.rules}
        protected = base64.b64encode(protect(json.dumps(payload, ensure_ascii=False).encode())).decode()
        atomic_json(self.root / "master-history" / (uuid.uuid4().hex + ".json"), {"data": protected})

    def toggle_rule(self, token, rule_id, reason):
        with self.lock:
            self.require_admin(token)
            if not reason.strip():
                raise ValueError("변경 사유를 입력하세요.")
            target = next(r for r in self.rules if r["id"] == rule_id)
            if target["enabled"] and sum(r["enabled"] for r in self.rules) <= 1:
                raise ValueError("최소 한 개의 검사 기준이 필요합니다.")
            target["enabled"] = not target["enabled"]
            try:
                self._save_rules()
            except Exception:
                target["enabled"] = not target["enabled"]
                raise
            self._protected_revision(rule_id, reason)
            self.audit("검사 기준 ON/OFF", rule_id=rule_id, enabled=target["enabled"])

    def delete_rule(self, token, rule_id, reason):
        with self.lock:
            self.require_admin(token)
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError("삭제 사유를 입력하세요.")
            target = next((r for r in self.rules if r['id'] == rule_id), None)
            if target is None:
                raise ValueError("이미 삭제되었거나 존재하지 않는 기준입니다.")
            if target.get('builtin'):
                raise ValueError("기본 기준은 삭제할 수 없습니다. OFF로 변경하세요.")
            if target['enabled'] and sum(r['enabled'] for r in self.rules) <= 1:
                raise ValueError("최소 한 개의 검사 기준이 필요합니다.")
            # Keep a protected pre-deletion revision, including the user's reason.
            # If backup or publication fails, keep the current in-memory rules.
            self._protected_revision(rule_id, reason)
            previous = self.rules
            self.rules = [r for r in previous if r['id'] != rule_id]
            try:
                self._save_rules()
            except Exception:
                self.rules = previous
                raise
            self.audit("관리자 기준 삭제", rule_id=rule_id, status="삭제 완료")

    def save_updates(self, token, auto, source, times):
        from .updates import validate_source
        import re
        self.require_admin(token)
        if source:
            validate_source(source)
        elif auto:
            raise ValueError("자동 업데이트를 켜려면 게시 폴더 또는 HTTPS 주소를 입력하세요.")
        if len(set(times)) != 2 or any(not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", t) for t in times):
            raise ValueError("서로 다른 두 확인 시각을 HH:MM 형식으로 입력하세요.")
        with self.lock:
            self.config.update(auto_update=bool(auto), update_source=source.strip(), check_times=times)
            atomic_json(self.config_path, self.config)
            self.audit("업데이트 설정 변경", enabled=bool(auto), source_kind="HTTPS" if source.startswith("https://") else "폴더")

    def acknowledge(self, version):
        with self.lock:
            self.config["ack_version"] = version
            atomic_json(self.config_path, self.config)
            self.audit("업데이트 내용 확인", version=version)
