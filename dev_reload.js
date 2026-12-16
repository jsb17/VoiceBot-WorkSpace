// Development transport only; application screens remain React components.
(() => {
  const bootVersion = __BOOT_VERSION__;
  let banner;
  function notice(text, failed = false) {
    if (!text) { banner?.remove(); banner = undefined; return; }
    if (!banner) {
      banner = document.createElement('div');
      banner.setAttribute('role', 'status');
      banner.dataset.workspaceReload = 'true';
      banner.style.cssText = 'position:fixed;bottom:18px;right:18px;left:18px;z-index:99999;padding:14px 18px;border-radius:9px;box-shadow:0 5px 25px #0002;font:14px/1.7 "Segoe UI","Malgun Gothic",sans-serif;white-space:pre-wrap;max-height:35vh;overflow:auto';
      document.body.append(banner);
    }
    banner.style.background = failed ? '#fff0ea' : '#eef6ff';
    banner.style.color = failed ? '#8b3020' : '#244b75';
    banner.textContent = text;
  }
  async function check() {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 4000);
    try {
      const response = await fetch('/__workspace/status', {cache:'no-store', signal:controller.signal});
      if (!response.ok) return;
      const state = await response.json();
      if (state.error) {
        notice('코드 반영에 실패했습니다. 마지막으로 정상 빌드된 화면을 유지합니다.\n' + state.error.slice(-3000), true);
      } else if (state.building) {
        notice('변경한 코드를 반영하고 있습니다.');
      } else if (state.version !== bootVersion) {
        if (document.querySelector('dialog[open], [data-reload-block="true"]')) {
          notice('새 코드가 준비됐습니다. 작성 중인 내용을 저장하거나 취소하고 창을 닫으면 자동 반영됩니다.');
        } else {
          location.reload();
        }
      } else {
        notice('');
      }
    } catch {
      // During a Python restart the endpoint is briefly unavailable. Retry.
    } finally {
      clearTimeout(timeout);
      setTimeout(check, 1000);
    }
  }
  setTimeout(check, 1000);
})();
