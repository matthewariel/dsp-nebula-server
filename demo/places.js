// The places of the real page (web/index.html, web/app.js) that page.js puts its notes at. scripts/build-demo.sh stops
// when an id or a class in here, or one page.css names, is not in web/ any more: a note would be missing without a word.
export const PLACES = {
  window: '#screen',                       // where a real server shows Steam's window
  windowLine: '#vnc-state',
  track: '#track',                         // the list of the setup's steps
  steps: '#setup-view .steps',             // how to sign in, step by step
  boxes: '.card, dialog form',             // what may hold a password field
  password: '.pin-fields, label',
  picker: '#upload-input',
  drop: '.drop',
  sending: '.upload button',               // Cancel: next to a file that waits or is sent
  pending: '#going .going-text p',
  settings: '#tab-settings .card > p',
};
