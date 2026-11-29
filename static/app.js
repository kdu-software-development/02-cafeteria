/* 중복 클릭을 줄이고 취소·수령 처리 전에 사용자 의사를 확인합니다. */
document.querySelectorAll('form[method="post"]').forEach(form => {
  form.addEventListener('submit', event => {
    if (event.defaultPrevented) return;
    if (form.dataset.busy === 'true') { event.preventDefault(); return; }
    if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) {
      event.preventDefault(); return;
    }
    form.dataset.busy = 'true';
    const button = form.querySelector('button[type="submit"], button:not([type])');
    if (button) { button.disabled = true; button.setAttribute('aria-busy', 'true'); }
  });
});
/* 브라우저 뒤로 가기 캐시에서 복원된 폼은 다시 사용할 수 있게 합니다. */
window.addEventListener('pageshow', () => {
  document.querySelectorAll('form[data-busy="true"]').forEach(form => {
    delete form.dataset.busy;
    const button = form.querySelector('button[type="submit"], button:not([type])');
    if (button) { button.disabled = false; button.removeAttribute('aria-busy'); }
  });
});

/* Confirm the scanned student's meal without changing its pickup state. */
const ticketInput = document.querySelector('#ticket_code');
const reviewButton = document.querySelector('[data-ticket-review]');
if (ticketInput && reviewButton) {
  ticketInput.addEventListener('input', () => {
    const summary = document.querySelector('[data-ticket-preview]');
    if (summary) summary.hidden = true;
    const submit = document.querySelector('#receive-submit');
    if (submit) submit.disabled = false;
  });
  reviewButton.addEventListener('click', () => {
    if (!ticketInput.reportValidity()) return;
    const link = new URL(reviewButton.dataset.url, window.location.origin);
    link.searchParams.set('code', ticketInput.value.trim());
    window.location.assign(link.href);
  });
}
