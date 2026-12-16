export class DesktopError extends Error {
  constructor(public readonly code: string, message: string) { super(message); }
}

export function publicError(error: unknown): string {
  if (error instanceof DesktopError) return error.message;
  return 'The action could not finish. Please try again.';
}
