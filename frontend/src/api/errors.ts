import type { ErrorBody, ErrorCode } from "./types";

/** Une erreur dite par l'API, avec son code du contrat. */
export class ApiError extends Error {
  readonly code: ErrorCode;
  readonly httpStatus: number;
  readonly resetsAt: string | undefined;
  readonly field: string | undefined;

  constructor(httpStatus: number, body: ErrorBody) {
    super(body.message);
    this.name = "ApiError";
    this.code = body.code;
    this.httpStatus = httpStatus;
    this.resetsAt = body.resets_at;
    this.field = body.field;
  }
}

/** Le serveur ne répond pas, ou la connexion a été coupée. */
export class NetworkError extends Error {
  constructor(message = "Le serveur ne répond pas. Vérifie qu’il est démarré.") {
    super(message);
    this.name = "NetworkError";
  }
}

export function hasCode(error: unknown, code: ErrorCode): boolean {
  return error instanceof ApiError && error.code === code;
}

export function errorText(error: unknown): string {
  if (error instanceof ApiError || error instanceof NetworkError) return error.message;
  return "Une erreur est arrivée. Réessaie dans un instant.";
}

export async function readError(response: Response): Promise<Error> {
  try {
    const body = (await response.json()) as { error?: ErrorBody };
    if (body.error?.code) return new ApiError(response.status, body.error);
  } catch {
    // Pas de JSON : la réponse vient du relais de Vite ou d'un proxy, pas de l'API.
  }
  if (response.status >= 502 || response.status === 500) return new NetworkError();
  return new ApiError(response.status, {
    code: "erreur_interne",
    message: "Une erreur est arrivée. Réessaie dans un instant.",
  });
}
