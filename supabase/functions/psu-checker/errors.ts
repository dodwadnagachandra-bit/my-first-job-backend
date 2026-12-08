// Error kinds of the PSU checker that change what happens next (see psu.ts and checker.ts).

/** The run's time is used up: the work is left for the next call (not an error of the site). */
export class OutOfTimeError extends Error {
  constructor(message = "no time left in this run") {
    super(message);
    this.name = "OutOfTimeError";
  }
}

/** The site answered with an error status (4xx/5xx). */
export class HttpError extends Error {
  constructor(public status: number, url: string) {
    super(`HTTP ${status} for ${url.slice(0, 200)}`);
    this.name = "HttpError";
  }
}

/** The PDF needs more computing time than the Edge Function may spend on it (the PC reads it instead). */
export class HeavyPdfError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "HeavyPdfError";
  }
}
