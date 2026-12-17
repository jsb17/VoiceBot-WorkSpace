"""Signed immutable-version updates. No transcript or master data in packages."""
from __future__ import annotations
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
import zipfile
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from . import VERSION, APP_ID
from .storage import atomic_json, now

MAX_PACKAGE = 200 * 1024 * 1024

def public_key():
    return (Path(__file__).parent / "publisher-public.key").read_text("ascii").strip()

def canonical_payload(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()

def version_tuple(version):
    if not isinstance(version, str) or not re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", version):
        raise ValueError("게시 버전 형식이 올바르지 않습니다.")
    return tuple(map(int, version.split(".")))

def verify_manifest(envelope, pinned_key=None):
    try:
        payload = envelope["payload"]
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(pinned_key or public_key(), validate=True))
        key.verify(base64.b64decode(envelope["signature"], validate=True), canonical_payload(payload))
        version_tuple(payload["version"])
        if payload["app_id"] != APP_ID or payload["filename"] != "STTPrivacyGuard-"+payload["version"]+".zip":
            raise ValueError()
        if not re.fullmatch(r"[a-f0-9]{64}", payload["sha256"]) or not 1 <= payload["size"] <= MAX_PACKAGE:
            raise ValueError()
        if not isinstance(payload["notes"], list) or len(payload["notes"]) > 50 or any(not isinstance(n,str) or len(n)>2000 for n in payload["notes"]):
            raise ValueError()
    except Exception as exc:
        raise ValueError("업데이트 게시 서명 또는 형식을 확인할 수 없습니다. 기존 버전을 유지합니다.") from exc
    return payload

def validate_source(source):
    source = source.strip()
    if source.lower().startswith("https://"):
        u = urlsplit(source)
        if not u.hostname or u.username or u.password or u.query or u.fragment:
            raise ValueError("인증정보·쿼리가 없는 HTTPS 게시 폴더 주소를 입력하세요.")
    elif not Path(source).is_absolute() or "://" in source:
        raise ValueError("공유 폴더의 전체 경로 또는 HTTPS 게시 폴더 주소를 입력하세요.")
    return source.rstrip("/\\")

class SecureRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https" or urlsplit(newurl).netloc != urlsplit(req.full_url).netloc:
            raise ValueError("업데이트 다운로드의 외부 호스트·HTTP 리디렉션을 차단했습니다.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def source_bytes(source, filename, limit):
    source = validate_source(source)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", filename):
        raise ValueError("올바르지 않은 게시 파일명입니다.")
    if source.startswith("https://"):
        with build_opener(SecureRedirect).open(Request(source+"/"+filename, headers={"User-Agent": APP_ID+"/"+VERSION}), timeout=15) as response:
            data = response.read(limit+1)
    else:
        with (Path(source)/filename).open("rb") as f:
            data = f.read(limit+1)
    if len(data) > limit:
        raise ValueError("게시 파일이 허용 크기를 초과했습니다.")
    return data

def verify_package(path, payload):
    path = Path(path)
    if path.stat().st_size != payload["size"]:
        raise ValueError("업데이트 파일 크기가 일치하지 않습니다.")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != payload["sha256"]:
            raise ValueError("업데이트 파일 무결성 검증에 실패했습니다.")
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) != 1 or entries[0].filename != "STTPrivacyGuard.exe" or entries[0].file_size > MAX_PACKAGE:
            raise ValueError("업데이트 ZIP에는 프로그램 실행파일 한 개만 포함해야 합니다.")
        if ((entries[0].external_attr >> 16) & 0o170000) == 0o120000:
            raise ValueError("바로가기 파일은 설치할 수 없습니다.")
        if archive.testzip() is not None:
            raise ValueError("업데이트 ZIP 내부 파일 검증에 실패했습니다.")

def check_update(store, current=VERSION):
    source = store.config.get("update_source", "")
    if not source:
        raise ValueError("관리자에서 업데이트 게시 폴더 또는 HTTPS 주소를 설정하세요.")
    envelope = json.loads(source_bytes(source, "latest.json", 512*1024))
    payload = verify_manifest(envelope)
    if store.config.get("failed_update_sha256") == payload["sha256"]:
        raise ValueError("이 게시 파일은 이전 설치 확인에 실패했습니다. 게시자가 새 버전을 게시해야 합니다.")
    store.audit("업데이트 확인", version=payload["version"], status="서명 확인")
    if version_tuple(payload["version"]) <= version_tuple(current):
        return {"available": False, "version": payload["version"], "notes": payload["notes"]}
    cache = store.root / "update-cache"
    cache.mkdir(exist_ok=True)
    target = cache / payload["filename"]
    temp = cache / (uuid.uuid4().hex+".part")
    try:
        temp.write_bytes(source_bytes(source, payload["filename"], MAX_PACKAGE))
        verify_package(temp, payload)
        os.replace(temp, target)
    finally:
        if temp.exists():
            temp.unlink()
    atomic_json(store.root / "pending-update.json", {"envelope": envelope, "package": str(target), "prepared_at": now()})
    store.audit("업데이트 준비", version=payload["version"], status="서명·ZIP 검증 완료, 설치 전")
    return {"available": True, "version": payload["version"], "notes": payload["notes"]}

def pending_update(store):
    path = store.root / "pending-update.json"
    if not path.exists():
        return None
    pending = json.loads(path.read_text("utf-8"))
    payload = verify_manifest(pending["envelope"])
    if version_tuple(payload["version"]) <= version_tuple(VERSION):
        return None
    verify_package(pending["package"], payload)
    return pending

def run_self_test(exe, expected_version, report_dir):
    report = Path(report_dir)/("self-test-"+uuid.uuid4().hex+".json")
    result = subprocess.run([str(exe), "--self-test", "--report", str(report)], timeout=60, creationflags=0x08000000 if os.name=="nt" else 0,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode or not report.exists():
        raise ValueError("새 프로그램 실행 검사에 실패했습니다.")
    status = json.loads(report.read_text("utf-8"))
    if status.get("ok") is not True or status.get("version") != expected_version or status.get("app_id") != APP_ID:
        raise ValueError("새 프로그램의 버전·실행 검사 결과가 일치하지 않습니다.")
    report.unlink()

def install_package(package, envelope, install_root, current, test_runner=run_self_test, pinned_key=None):
    root = Path(install_root).resolve()
    metadata = json.loads((root/"install.json").read_text("utf-8"))
    if metadata.get("app_id") != APP_ID:
        raise ValueError("설치 경로를 확인할 수 없습니다.")
    payload = verify_manifest(envelope, pinned_key)
    if version_tuple(payload["version"]) <= version_tuple(current):
        raise ValueError("동일 버전 재설치·이전 버전 덮어쓰기는 허용하지 않습니다.")
    verify_package(package, payload)
    versions = root/"versions"
    versions.mkdir(exist_ok=True)
    target = versions/payload["version"]
    if target.exists():
        raise ValueError("같은 버전 폴더가 이미 있습니다. 게시 버전을 올려 다시 배포하세요.")
    stage = versions/("candidate-"+uuid.uuid4().hex)
    stage.mkdir()
    try:
        with zipfile.ZipFile(package) as archive:
            (stage/"STTPrivacyGuard.exe").write_bytes(archive.read("STTPrivacyGuard.exe"))
        test_runner(stage/"STTPrivacyGuard.exe", payload["version"], stage)
        atomic_json(stage/"release.json", envelope)
        os.replace(stage, target)
    except Exception:
        # Deliberately retain failed isolated candidates for diagnosis; never touch active data.
        raise
    return target, payload

def apply_pending(store, install_root):
    pending = pending_update(store)
    if not pending:
        return False
    root = Path(install_root).resolve()
    active_path = root/"active.json"
    previous = json.loads(active_path.read_text("utf-8"))
    target, payload = install_package(pending["package"], pending["envelope"], root, previous["version"])
    ready = store.root/("ready-"+uuid.uuid4().hex+".json")
    nonce = uuid.uuid4().hex
    atomic_json(active_path, {"version": payload["version"], "previous": previous["version"]})
    child = None
    try:
        child = subprocess.Popen([str(target/"STTPrivacyGuard.exe"), "--direct", "--install-root", str(root), "--data-dir", str(store.root), "--ready-file", str(ready), "--ready-nonce", nonce, "--skip-auto"], creationflags=0x08000000)
        deadline = time.monotonic()+45
        while time.monotonic()<deadline:
            if ready.exists():
                state = json.loads(ready.read_text("utf-8"))
                # PyInstaller one-file uses a bootloader parent plus the UI child.
                process_matches = child.pid in (state.get("pid"), state.get("parent_pid"))
                path_matches = Path(state.get("executable", "")).resolve() == (target/"STTPrivacyGuard.exe").resolve()
                if state.get("version") == payload["version"] and state.get("nonce") == nonce and process_matches and path_matches and child.poll() is None:
                    store.audit("업데이트 설치 완료", version=payload["version"], status="새 프로그램 화면 시작 확인")
                    metadata = json.loads((root/"install.json").read_text("utf-8"))
                    metadata["version"] = payload["version"]
                    atomic_json(root/"install.json", metadata)
                    (store.root/"pending-update.json").unlink(missing_ok=True)
                    ready.unlink(missing_ok=True)
                    return True
            if child.poll() is not None:
                break
            time.sleep(.25)
        raise ValueError("새 프로그램 화면 시작을 확인하지 못했습니다.")
    except Exception:
        if child and child.poll() is None:
            subprocess.run(["taskkill.exe", "/PID", str(child.pid), "/T", "/F"], creationflags=0x08000000, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
            child.wait(timeout=10)
        atomic_json(active_path, previous)
        store.config["failed_update_sha256"] = payload["sha256"]
        atomic_json(store.config_path, store.config)
        (store.root/"pending-update.json").unlink(missing_ok=True)
        store.audit("업데이트 롤백", version=payload["version"], status="기존 버전 복구")
        raise

def launch_update(store, install_root):
    if not getattr(sys, "frozen", False) or not install_root:
        raise ValueError("설치된 실행파일에서만 업데이트를 적용할 수 있습니다.")
    if not pending_update(store):
        raise ValueError("설치할 업데이트가 준비되지 않았습니다.")
    subprocess.Popen([sys.executable, "--apply-update", "--install-root", str(install_root), "--data-dir", str(store.root), "--parent-pid", str(os.getpid())], creationflags=0x08000000)
