"""Les erreurs des agents, séparées selon ce qu'il faut en faire."""


class ToolInputError(ValueError):
    """L'agent a mal utilisé un outil. Le message lui est rendu pour qu'il corrige."""


class ModelsUnavailable(RuntimeError):
    """Aucun modèle LLM ne répond. L'utilisateur voit « problème technique », pas « je n'ai pas la réponse »."""


class CallLimitReached(RuntimeError):
    """L'agent a utilisé tous ses appels sans conclure."""
