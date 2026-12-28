// A refusal, as bin/dsp-web answers it: { ok: false, error: CODE, message, ...extra } with an HTTP status.
export class Refuse extends Error {
  constructor(status, code, message, extra = {}) {
    super(message);
    Object.assign(this, { status, code, extra });
  }
}
