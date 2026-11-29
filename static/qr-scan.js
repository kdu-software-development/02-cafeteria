/* QR pictures stay in this browser. Reading a code never submits the form. */
(() => {
  const start = document.querySelector('[data-qr-start]');
  if (!start) return;
  const stop = document.querySelector('[data-qr-stop]');
  const choose = document.querySelector('[data-qr-choose]');
  const capture = document.querySelector('#qr-capture');
  const file = document.querySelector('#qr-file');
  const video = document.querySelector('#qr-video');
  const message = document.querySelector('#qr-status');
  const input = document.querySelector('#ticket_code');
  const canvas = document.createElement('canvas');
  const context = canvas.getContext('2d', {willReadFrequently: true});
  const liveAvailable = window.isSecureContext && !!navigator.mediaDevices?.getUserMedia;
  let stream = null, frame = null, generation = 0, photoGeneration = 0, lastScan = 0;

  function status(text, state = '') {
    message.textContent = text;
    message.dataset.state = state;
  }
  function closeCamera() {
    generation++;
    if (frame !== null) cancelAnimationFrame(frame);
    frame = null;
    if (stream) stream.getTracks().forEach(track => track.stop());
    stream = null;
    video.srcObject = null;
    video.hidden = true;
    start.disabled = false;
    stop.hidden = true;
  }
  function found(value) {
    let code = value.trim();
    if (/^https?:\/\//i.test(code)) {
      try {
        const link = new URL(code);
        if (link.pathname !== '/admin/scan' || link.username || link.password) return false;
        code = link.searchParams.get('code') || '';
      } catch (_) { return false; }
    }
    if (!/^[A-Za-z0-9_-]{20,120}$/.test(code)) return false;
    input.value = code;
    input.dispatchEvent(new Event('input', {bubbles: true}));
    closeCamera();
    status('식권 QR을 읽었습니다. ‘식권 정보 확인’에서 학생과 준비 상태를 확인해 주세요.', 'success');
    return true;
  }
  function read(source, width, height, limit, crop = false) {
    const side = Math.min(width, height);
    const sw = crop ? side : width, sh = crop ? side : height;
    const ratio = Math.min(1, limit / Math.max(sw, sh));
    canvas.width = Math.max(1, Math.round(sw * ratio));
    canvas.height = Math.max(1, Math.round(sh * ratio));
    context.drawImage(source, crop ? (width - side) / 2 : 0,
      crop ? (height - side) / 2 : 0, sw, sh, 0, 0, canvas.width, canvas.height);
    const pixels = context.getImageData(0, 0, canvas.width, canvas.height);
    return jsQR(pixels.data, pixels.width, pixels.height, {inversionAttempts: 'attemptBoth'});
  }
  function scan(timestamp = 0) {
    if (!stream) return;
    if (timestamp && timestamp - lastScan < 160) { frame = requestAnimationFrame(scan); return; }
    lastScan = timestamp;
    try {
      if (video.readyState >= 2 && video.videoWidth) {
        const result = read(video, video.videoWidth, video.videoHeight, 800);
        if (result?.data) {
          if (found(result.data)) return;
          status('학식 식권 QR을 보여 주세요. 이 QR은 식권 코드가 아닙니다.', 'error');
        }
      }
      frame = requestAnimationFrame(scan);
    } catch (_) {
      closeCamera();
      status('실시간 읽기에 실패했습니다. ‘QR 사진 선택’으로 촬영한 사진을 읽어 주세요.', 'error');
    }
  }
  function selectPicture(picker) {
    closeCamera();
    photoGeneration++;
    picker.value = '';
    picker.click(); // Keep this in the original user gesture, including on HTTP.
  }
  start.textContent = liveAvailable ? '실시간 QR 스캔' : 'QR 촬영하기';
  status(liveAvailable
    ? '카메라를 켜고 학생의 식권 QR을 비춰 주세요. 사진으로도 읽을 수 있어요.'
    : '‘QR 촬영하기’로 학생의 QR을 찍고 사진 사용을 눌러 주세요. 사진 선택 화면이 열리면 카메라를 선택하세요.');
  if (input.value) status('QR 링크에서 식권 코드를 가져왔습니다. 위 식권 정보와 준비 상태를 확인해 주세요.', 'success');

  start.addEventListener('click', async () => {
    if (!liveAvailable) { selectPicture(capture); return; }
    if (start.disabled || stream) return;
    if (typeof jsQR !== 'function') {
      status('QR 읽기 파일을 불러오지 못했습니다. 새로고침해 주세요.', 'error'); return;
    }
    photoGeneration++;
    input.value = '';
    input.dispatchEvent(new Event('input', {bubbles: true}));
    start.disabled = true;
    stop.hidden = false;
    const current = ++generation;
    status('카메라 권한을 허용해 주세요.');
    try {
      const camera = await navigator.mediaDevices.getUserMedia({
        video: {facingMode: {ideal: 'environment'}}, audio: false
      });
      if (current !== generation) { camera.getTracks().forEach(t => t.stop()); return; }
      stream = camera;
      video.srcObject = camera;
      video.hidden = false;
      await video.play();
      if (current !== generation) return;
      status('학생의 식권 QR 전체가 화면에 들어오게 비춰 주세요.');
      scan();
    } catch (error) {
      if (current !== generation) return;
      closeCamera();
      status(error.name === 'NotAllowedError'
        ? '카메라 권한이 허용되지 않았습니다. 브라우저 권한을 허용하거나 ‘QR 사진 선택’을 이용하세요.'
        : '카메라를 열지 못했습니다. ‘QR 사진 선택’에서 촬영하거나 저장된 QR을 골라 주세요.', 'error');
    }
  });
  choose.addEventListener('click', () => selectPicture(file));
  stop.addEventListener('click', () => { closeCamera(); status('카메라를 종료했습니다.'); });

  async function readPicture(event) {
    const photo = event.target.files?.[0];
    if (!photo) return;
    closeCamera();
    const current = ++photoGeneration;
    input.value = '';
    input.dispatchEvent(new Event('input', {bubbles: true}));
    if (photo.size > 20 * 1024 * 1024) {
      status('사진은 20MB 이하로 선택해 주세요.', 'error'); return;
    }
    if (photo.type && !photo.type.startsWith('image/')) {
      status('QR이 있는 사진 파일을 선택해 주세요.', 'error'); return;
    }
    if (typeof jsQR !== 'function') {
      status('QR 읽기 파일을 불러오지 못했습니다. 새로고침해 주세요.', 'error'); return;
    }
    const url = URL.createObjectURL(photo);
    const picture = new Image();
    status('사진에서 QR을 읽고 있어요…');
    try {
      await new Promise((resolve, reject) => {
        picture.onload = resolve;
        picture.onerror = reject;
        picture.src = url;
      });
      let detected = false;
      for (const [limit, crop] of [[1000, false], [1600, false], [1200, true]]) {
        await new Promise(resolve => setTimeout(resolve, 0));
        if (current !== photoGeneration) return;
        const result = read(picture, picture.naturalWidth, picture.naturalHeight, limit, crop);
        if (result?.data) {
          detected = true;
          if (found(result.data)) return;
        }
      }
      status(detected
        ? '학식 식권 QR이 아닙니다. 학생의 예약 식권 화면에 있는 QR을 선택해 주세요.'
        : 'QR을 찾지 못했습니다. QR 전체가 크고 선명하게 나오도록 가까이서 다시 찍어 주세요.', 'error');
    } catch (_) {
      if (current === photoGeneration)
        status('사진을 읽지 못했습니다. JPG·PNG 사진이나 QR 화면 캡처를 선택해 주세요.', 'error');
    } finally {
      URL.revokeObjectURL(url);
      picture.src = '';
      if (current === photoGeneration) { canvas.width = 1; canvas.height = 1; }
    }
  }
  capture.addEventListener('change', readPicture);
  file.addEventListener('change', readPicture);
  window.addEventListener('pagehide', () => { photoGeneration++; closeCamera(); });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden && stream) { closeCamera(); status('카메라를 종료했습니다. 다시 스캔하려면 버튼을 눌러 주세요.'); }
  });
})();
