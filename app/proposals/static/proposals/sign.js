const form = document.querySelector('#confirm');
const signatureCanvas = document.querySelector('#signature-pad');
const signatureInput = form.elements.namedItem('signature');
const signatureClear = document.querySelector('#signature-clear');
const signatureError = document.querySelector('#signature-error');
const placeSigned = document.querySelector('#place-signed');
const placeSignedInput = document.querySelector('#place-signed-input');
let signing = false;
let signatureDirty = false;

function showPlaceSigned() {
  placeSigned.hidden = !signatureDirty;
}

function fitSignature() {
  const ratio = Math.max(1, Math.min(2, window.devicePixelRatio || 1));
  const width = Math.max(280, Math.floor(signatureCanvas.clientWidth || 600));
  const height = 160;
  if (signatureCanvas.width === Math.round(width * ratio) && signatureCanvas.height === Math.round(height * ratio)) return;
  const previous = signatureDirty ? signatureCanvas.toDataURL('image/png') : '';
  signatureCanvas.width = Math.round(width * ratio);
  signatureCanvas.height = Math.round(height * ratio);
  const ctx = signatureCanvas.getContext('2d');
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.lineWidth = 2.2;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.strokeStyle = '#111';
  if (!previous) return;
  const img = new Image();
  img.onload = () => ctx.drawImage(img, 0, 0, width, height);
  img.src = previous;
}

function signaturePoint(event) {
  const rect = signatureCanvas.getBoundingClientRect();
  return { x: event.clientX - rect.left, y: event.clientY - rect.top };
}

signatureCanvas.addEventListener('pointerdown', event => {
  fitSignature();
  signing = true;
  signatureCanvas.setPointerCapture(event.pointerId);
  const point = signaturePoint(event);
  const ctx = signatureCanvas.getContext('2d');
  ctx.beginPath();
  ctx.moveTo(point.x, point.y);
  event.preventDefault();
});

signatureCanvas.addEventListener('pointermove', event => {
  if (!signing) return;
  const point = signaturePoint(event);
  const ctx = signatureCanvas.getContext('2d');
  ctx.lineTo(point.x, point.y);
  ctx.stroke();
  signatureDirty = true;
  event.preventDefault();
});

function finishSignature(event) {
  if (!signing) return;
  signing = false;
  try { signatureCanvas.releasePointerCapture(event.pointerId); } catch (error) { /* already released */ }
  if (!signatureDirty) return;
  signatureInput.value = signatureCanvas.toDataURL('image/png');
  signatureError.hidden = true;
  showPlaceSigned();
}

signatureCanvas.addEventListener('pointerup', finishSignature);
signatureCanvas.addEventListener('pointercancel', finishSignature);
signatureClear.addEventListener('click', () => {
  signing = false;
  signatureDirty = false;
  signatureInput.value = '';
  showPlaceSigned();
  const ctx = signatureCanvas.getContext('2d');
  ctx.save();
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, signatureCanvas.width, signatureCanvas.height);
  ctx.restore();
});
window.addEventListener('resize', () => fitSignature());

form.addEventListener('submit', event => {
  if (signatureInput.value.startsWith('data:image/png;base64,')) return;
  event.preventDefault();
  signatureError.hidden = false;
  signatureCanvas.scrollIntoView({ behavior: 'smooth', block: 'center' });
});

const openSign = document.querySelector('#open-sign');
const signWrap = document.querySelector('#sign-wrap');

function revealSignForm() {
  signWrap.hidden = false;
  openSign.hidden = true;
  fitSignature();
  signWrap.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

openSign.addEventListener('click', revealSignForm);
if (!signWrap.hidden) fitSignature();

if (placeSignedInput && placeSignedInput.value) showPlaceSigned();
